import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/features/profile/data/datasources/rental_pickup_location_remote_data_source.dart';
import 'package:frontend/features/profile/presentation/bloc/rental_pickup_tracking_cubit.dart';
import 'package:frontend/features/profile/presentation/pages/rentals/rental_handover_page.dart';
import 'package:geolocator/geolocator.dart';
import 'package:latlong2/latlong.dart';

void main() {
  test('reroutes only on the first fix or after moving at least 25 m', () {
    const origin = LatLng(13.745, 100.53);
    expect(RentalHandoverPage.needsReroute(null, origin), isTrue);
    // ประมาณ 11 ม. ถือเป็น GPS แกว่ง
    expect(
      RentalHandoverPage.needsReroute(origin, const LatLng(13.7451, 100.53)),
      isFalse,
    );
    // ประมาณ 33 ม. ผู้ใช้ขยับจริง
    expect(
      RentalHandoverPage.needsReroute(origin, const LatLng(13.7453, 100.53)),
      isTrue,
    );
  });

  testWidgets(
    'requests GPS on entry, follows both positions and stops sharing',
    (tester) async {
      final previous = GeolocatorPlatform.instance;
      final gps = _RouteGeolocator();
      GeolocatorPlatform.instance = gps;
      addTearDown(() async {
        GeolocatorPlatform.instance = previous;
        await gps.positions.close();
      });

      const first = LatLng(13.745, 100.53);
      const next = LatLng(13.746, 100.53);
      const peer = LatLng(13.747, 100.54);
      final updates = <({String? shareId, LatLng? point})>[];
      final tracking = RentalPickupTrackingCubit(
        sync: ({shareId, point}) async {
          updates.add((shareId: shareId, point: point));
          return const RentalPickupPeerLocation(
            peer,
            isOwner: true,
            remaining: Duration(seconds: 4),
          );
        },
      );

      tracking.setActive(true);
      await tester.pump();
      expect(gps.permissionRequests, 1);
      expect(gps.positions.hasListener, isTrue);
      expect(updates.single.shareId, isNull);
      expect(tracking.state.peer?.point, peer);

      gps.positions.add(_position(first));
      await tester.pump();
      gps.initial.complete(_position(const LatLng(13.74, 100.52)));
      await tester.pump();
      expect(tracking.state.own, first);
      expect(updates.length, 1);

      tracking.toggleSharing();
      await tester.pump();
      final shareId = updates.last.shareId;
      expect(shareId, isNotNull);
      expect(updates.last.point, first);

      gps.positions.add(_position(next));
      await tester.pump(const Duration(seconds: 5));
      expect(tracking.state.own, next);
      expect(updates.last, (shareId: shareId, point: next));

      tracking.setActive(false);
      await tester.pump();
      expect(updates.last, (shareId: shareId, point: null));
      expect(tracking.state.sharing, isFalse);
      expect(tracking.state.peer, isNull);
      expect(gps.positions.hasListener, isFalse);
      final stopped = updates.length;
      await tester.pump(const Duration(seconds: 15));
      expect(updates.length, stopped);
      await tracking.close();
    },
  );

  testWidgets('removes the peer pin when its last position expires', (
    tester,
  ) async {
    final previous = GeolocatorPlatform.instance;
    final gps = _RouteGeolocator();
    GeolocatorPlatform.instance = gps;
    addTearDown(() async {
      GeolocatorPlatform.instance = previous;
      await gps.positions.close();
    });
    final tracking = RentalPickupTrackingCubit(
      sync: ({shareId, point}) async => const RentalPickupPeerLocation(
        LatLng(13.747, 100.54),
        isOwner: false,
        remaining: Duration(seconds: 2),
      ),
    );
    tracking.setActive(true);
    await tester.pump();
    expect(tracking.state.peer, isNotNull);
    await tester.pump(const Duration(seconds: 2));
    expect(tracking.state.peer, isNull);
    gps.initial.complete(_position(const LatLng(13.745, 100.53)));
    await tester.pump();
    await tracking.close();
  });
}

class _RouteGeolocator extends GeolocatorPlatform {
  final initial = Completer<Position>();
  final positions = StreamController<Position>.broadcast();
  LocationPermission _permission = LocationPermission.denied;
  int permissionRequests = 0;

  @override
  Future<LocationPermission> checkPermission() async => _permission;

  @override
  Future<LocationPermission> requestPermission() async {
    permissionRequests++;
    return _permission = LocationPermission.whileInUse;
  }

  @override
  Future<Position> getCurrentPosition({LocationSettings? locationSettings}) =>
      initial.future;

  @override
  Stream<Position> getPositionStream({LocationSettings? locationSettings}) =>
      positions.stream;
}

Position _position(LatLng point) => Position(
  longitude: point.longitude,
  latitude: point.latitude,
  timestamp: DateTime.now(),
  accuracy: 1,
  altitude: 0,
  altitudeAccuracy: 0,
  heading: 0,
  headingAccuracy: 0,
  speed: 0,
  speedAccuracy: 0,
);
