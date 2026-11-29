import 'package:flutter/services.dart';

const identityCardAspectRatio = 85.6 / 53.98;

/// สัดส่วนกรอบรูปคู่บัตร (กว้าง:สูง) ต้องตรงกันทั้งพรีวิวและภาพที่ตัด
const identitySelfieWithCardAspectRatio = 0.75;
const _channel = MethodChannel('yuemnoi/identity_card_photo');

/// ตัดภาพถ่ายให้เหลือเฉพาะส่วนที่เห็นในกรอบ โดยกรอบอยู่กลางพรีวิวและมีสัดส่วน
/// [cropAspectRatio] (ค่า native ยังใช้ชื่อ `cardAspectRatio` เพื่อไม่ต้องแก้ channel)
Future<Uint8List> prepareIdentityCardPhoto(
  String path, {
  required double previewAspectRatio,
  double cropAspectRatio = identityCardAspectRatio,
}) async {
  final jpeg = await _channel.invokeMethod<Uint8List>('prepare', {
    'path': path,
    'previewAspectRatio': previewAspectRatio,
    'cardAspectRatio': cropAspectRatio,
  });
  if (jpeg == null || jpeg.isEmpty) {
    throw const FormatException('Cannot prepare card photo');
  }
  return jpeg;
}
