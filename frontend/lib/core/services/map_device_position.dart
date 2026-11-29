import 'package:geolocator/geolocator.dart';

Future<Position?> getMapDevicePosition({bool requestPermission = true}) async {
  if (!await authorizeMapDevicePosition(requestPermission: requestPermission)) {
    return null;
  }
  return readMapDevicePosition();
}

Future<bool> authorizeMapDevicePosition({required bool requestPermission}) async {
  var permission = await Geolocator.checkPermission();
  if (requestPermission && permission == LocationPermission.denied) {
    permission = await Geolocator.requestPermission();
  }
  return permission == LocationPermission.whileInUse ||
      permission == LocationPermission.always;
}

Future<Position> readMapDevicePosition() => Geolocator.getCurrentPosition(
  locationSettings: const LocationSettings(
    accuracy: LocationAccuracy.high,
    timeLimit: Duration(seconds: 10),
  ),
);

Stream<Position> watchMapDevicePositions() => Geolocator.getPositionStream(
  locationSettings: const LocationSettings(
    accuracy: LocationAccuracy.high,
    distanceFilter: 5,
  ),
);
