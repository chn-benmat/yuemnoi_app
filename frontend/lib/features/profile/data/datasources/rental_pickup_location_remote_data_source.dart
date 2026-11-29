import 'package:latlong2/latlong.dart';

import '../../../../core/models/pickup_location.dart';
import '../../../../core/network/api_client.dart';
import '../../../../core/network/auth_session.dart';

class RentalPickupPeerLocation {
  const RentalPickupPeerLocation(
    this.point, {
    required this.isOwner,
    required this.remaining,
  });

  final LatLng point;
  final bool isOwner;
  final Duration remaining;
}

class RentalPickupLocationRemoteDataSource {
  const RentalPickupLocationRemoteDataSource(this.bookingId, this.actor);

  static final _api = DioApiClient(requestTimeout: const Duration(seconds: 4));
  final int bookingId;
  final String actor;

  Future<RentalPickupPeerLocation?> sync({
    String? shareId,
    LatLng? point,
  }) async {
    final token = AuthSession.accessToken;
    if (token == null || AuthSession.userId != actor) {
      throw const ApiClientException(
        ApiClientErrorType.invalidResponse,
        statusCode: 401,
      );
    }
    final path = '/api/rentals/$bookingId/pickup-location';
    final headers = {'Authorization': 'Bearer $token'};
    final response = shareId == null
        ? await _api.get(path, headers: headers)
        : await _api.put(
            path,
            headers: headers,
            data: {
              'share_id': shareId,
              if (point != null) ...{
                'latitude': point.latitude,
                'longitude': point.longitude,
              },
            },
          );
    if (response.statusCode != 200) {
      throw ApiClientException(
        ApiClientErrorType.invalidResponse,
        statusCode: response.statusCode,
      );
    }
    final data = response.data;
    if (data is! Map || data['peer'] is! Map) return null;
    final peer = data['peer'] as Map;
    final coords = mapPoint(peer['latitude'], peer['longitude']);
    final remaining = peer['remaining_ms'];
    if (coords == null || remaining is! int || remaining <= 0) return null;
    return RentalPickupPeerLocation(
      coords,
      isOwner: peer['is_owner'] == true,
      remaining: Duration(milliseconds: remaining),
    );
  }
}
