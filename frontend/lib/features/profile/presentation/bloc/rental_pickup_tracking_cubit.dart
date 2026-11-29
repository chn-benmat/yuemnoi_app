import 'dart:async';
import 'dart:math';

import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:geolocator/geolocator.dart';
import 'package:latlong2/latlong.dart';

import '../../../../core/models/pickup_location.dart';
import '../../../../core/network/api_client.dart';
import '../../../../core/services/map_device_position.dart';
import '../../data/datasources/rental_pickup_location_remote_data_source.dart';

typedef PickupTrackingState = ({
  LatLng? own,
  RentalPickupPeerLocation? peer,
  bool sharing,
  bool canShare,
});

class RentalPickupTrackingCubit extends Cubit<PickupTrackingState> {
  RentalPickupTrackingCubit({
    Future<RentalPickupPeerLocation?> Function({
      String? shareId,
      LatLng? point,
    })?
    sync,
  }) : _syncLocation = sync,
       super((own: null, peer: null, sharing: false, canShare: sync != null));

  final Future<RentalPickupPeerLocation?> Function({
    String? shareId,
    LatLng? point,
  })?
  _syncLocation;
  static const _syncInterval = Duration(seconds: 5);
  bool _active = false;
  bool _syncBlocked = false;
  int _generation = 0;
  StreamSubscription<Position>? _positions;
  Future<bool>? _locating;
  Timer? _poll;
  Timer? _peerExpiry;
  Future<void>? _request;
  bool _refreshPending = false;
  String? _shareId;

  bool get active => _active;

  void setActive(bool active) {
    if (_active == active) return;
    _active = active;
    _generation++;
    if (active) {
      unawaited(locate());
      if (_syncLocation != null && !_syncBlocked) {
        _poll = Timer.periodic(_syncInterval, (_) => _refresh());
        _refresh();
      }
      return;
    }
    _positions?.cancel();
    _positions = null;
    _locating = null;
    _poll?.cancel();
    _peerExpiry?.cancel();
    _stopSharing();
    emit((own: null, peer: null, sharing: false, canShare: state.canShare));
  }

  Future<bool> locate() {
    if (!_active) return Future.value(false);
    final generation = _generation;
    return _locating ??= _locate(generation).whenComplete(() {
      if (_generation == generation) _locating = null;
    });
  }

  Future<bool> _locate(int generation) async {
    try {
      final allowed = await authorizeMapDevicePosition(requestPermission: true);
      if (generation != _generation || !allowed) return false;
      _positions ??= watchMapDevicePositions().listen(
        _updatePosition,
        onError: (Object _) => _positionStreamEnded(generation),
        onDone: () => _positionStreamEnded(generation),
        cancelOnError: true,
      );
      if (state.own != null) return true;
      final position = await readMapDevicePosition();
      if (generation != _generation) return false;
      if (_positions != null && state.own == null) _updatePosition(position);
    } catch (_) {
      // สตรีมยังอาจส่งพิกัดได้ภายหลังเมื่อการอ่านพิกัดครั้งแรกหมดเวลา
    }
    return generation == _generation && state.own != null;
  }

  void _updatePosition(Position position) {
    if (!_active) return;
    final own = mapPoint(position.latitude, position.longitude);
    if (own == null || own == state.own) return;
    emit((
      own: own,
      peer: state.peer,
      sharing: state.sharing,
      canShare: state.canShare,
    ));
  }

  void _positionStreamEnded(int generation) {
    if (generation != _generation) return;
    _positions = null;
    _stopSharing();
    emit((
      own: null,
      peer: state.peer,
      sharing: false,
      canShare: state.canShare,
    ));
  }

  void toggleSharing() {
    if (!_active || _syncBlocked || _syncLocation == null || state.own == null)
      return;
    if (_shareId != null) {
      _stopSharing();
    } else {
      final random = Random.secure();
      _shareId = List.generate(
        16,
        (_) => random.nextInt(256),
      ).map((byte) => byte.toRadixString(16).padLeft(2, '0')).join();
    }
    emit((
      own: state.own,
      peer: state.peer,
      sharing: _shareId != null,
      canShare: state.canShare,
    ));
    if (_shareId != null) _refresh();
  }

  void _stopSharing() {
    final shareId = _shareId;
    if (shareId == null) return;
    _shareId = null;
    unawaited(_clearSharedLocation(shareId, _request));
  }

  Future<void> _clearSharedLocation(
    String shareId,
    Future<void>? request,
  ) async {
    try {
      // ให้การหยุดแชร์ตามหลังคำขอส่งพิกัดที่ยังค้างอยู่
      await request;
      await _syncLocation!(shareId: shareId);
    } catch (_) {
      // พิกัดที่ส่งครั้งล่าสุดจะหมดอายุเองเมื่อเครือข่ายขาดหาย
    }
  }

  void _refresh() {
    if (!_active || _syncBlocked) return;
    if (_request != null) {
      _refreshPending = true;
      return;
    }
    _refreshPending = false;
    final shareId = state.own == null ? null : _shareId;
    final request = _request = _refreshPeer(
      _generation,
      shareId,
      shareId == null ? null : state.own,
    );
    unawaited(
      request.whenComplete(() {
        _request = null;
        if (_refreshPending) _refresh();
      }),
    );
  }

  Future<void> _refreshPeer(
    int generation,
    String? shareId,
    LatLng? own,
  ) async {
    final elapsed = Stopwatch()..start();
    try {
      final peer = await _syncLocation!(shareId: shareId, point: own);
      if (generation != _generation) return;
      _peerExpiry?.cancel();
      final remaining = (peer?.remaining ?? Duration.zero) - elapsed.elapsed;
      _setPeer(remaining > Duration.zero ? peer : null);
      if (remaining > Duration.zero) {
        _peerExpiry = Timer(remaining, () => _setPeer(null));
      }
    } on ApiClientException catch (error) {
      if (generation != _generation ||
          !const {401, 403, 404, 409}.contains(error.statusCode)) {
        return;
      }
      _syncBlocked = true;
      _poll?.cancel();
      _peerExpiry?.cancel();
      _stopSharing();
      emit((own: state.own, peer: null, sharing: false, canShare: false));
    } catch (_) {
      // ลองใหม่ตามรอบถัดไปและนำหมุดออกตามเวลาหมดอายุเดิม
    }
  }

  void _setPeer(RentalPickupPeerLocation? peer) {
    emit((
      own: state.own,
      peer: peer,
      sharing: state.sharing,
      canShare: state.canShare,
    ));
  }

  @override
  Future<void> close() {
    setActive(false);
    return super.close();
  }
}
