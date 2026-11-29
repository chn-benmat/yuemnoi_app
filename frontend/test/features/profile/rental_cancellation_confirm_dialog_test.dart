import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/core/widgets/app_dialog.dart';
import 'package:frontend/features/profile/domain/usecases/update_booking_status_usecase.dart';
import 'package:frontend/features/profile/presentation/widgets/rentals/rental_pickup_payment_modal.dart';
import 'package:mocktail/mocktail.dart';

class _MockUpdateBookingStatusUseCase extends Mock
    implements UpdateBookingStatusUseCase {}

void main() {
  const imagePickerChannel = MethodChannel('plugins.flutter.io/image_picker');

  setUp(() {
    // จำลองการเลือกรูปโดยไม่เปิดกล้องหรือคลังรูปจริง
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(
          imagePickerChannel,
          (call) async => 'evidence-not-on-disk.jpg',
        );
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(imagePickerChannel, null);
  });

  Future<void> openReadyCancellationSheet(WidgetTester tester) async {
    tester.view.physicalSize = const Size(430, 932);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);

    // ฟอนต์ทดสอบวาดอักษรไทยกว้างเท่าขนาดฟอนต์ทุกตัว ทำให้หัวข้อใน sheet ล้นแนวนอน
    // ซึ่งไม่เกี่ยวกับ popup ที่ทดสอบ จึงข้ามเฉพาะ error overflow นี้ error อื่นยังทำให้เทสต์ล้ม
    final previousOnError = FlutterError.onError;
    FlutterError.onError = (details) {
      if (details.exceptionAsString().contains('A RenderFlex overflowed')) {
        return;
      }
      previousOnError?.call(details);
    };
    addTearDown(() => FlutterError.onError = previousOnError);

    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => showModalBottomSheet<bool>(
                context: context,
                isScrollControlled: true,
                useRootNavigator: true,
                // ไม่มี bookingId จึงหยุดก่อนเรียก API จริงหลังยืนยัน
                builder: (_) => RentalCancellationModal(
                  itemTitle: 'Sony A7 IV',
                  updateBookingStatusUseCase: _MockUpdateBookingStatusUseCase(),
                ),
              ),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('มีตำหนิ แตกหัก หรือชำรุดเสียหาย'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('เพิ่มรูปภาพ'));
    await tester.tap(find.text('เพิ่มรูปภาพ'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('เลือกจากคลังรูปภาพ'));
    await tester.pumpAndSettle();
    expect(find.text('แนบแล้ว 1 ภาพ'), findsOneWidget);
  }

  Finder submitButton() =>
      find.widgetWithText(ElevatedButton, 'ยืนยันการยกเลิกการเช่า');

  Future<void> openConfirmDialog(WidgetTester tester) async {
    await tester.ensureVisible(submitButton());
    await tester.tap(submitButton());
    await tester.pumpAndSettle();
    expect(find.byType(AppDialog), findsOneWidget);
  }

  testWidgets('back and tapping outside close only the confirm popup', (
    tester,
  ) async {
    await openReadyCancellationSheet(tester);

    await openConfirmDialog(tester);
    await tester.tap(find.text('ย้อนกลับ'));
    await tester.pumpAndSettle();
    expect(find.byType(AppDialog), findsNothing);
    expect(find.byType(RentalCancellationModal), findsOneWidget);
    expect(find.text('แนบแล้ว 1 ภาพ'), findsOneWidget);

    await openConfirmDialog(tester);
    await tester.tapAt(const Offset(8, 8));
    await tester.pumpAndSettle();
    expect(find.byType(AppDialog), findsNothing);
    expect(find.byType(RentalCancellationModal), findsOneWidget);
    expect(find.text('แนบแล้ว 1 ภาพ'), findsOneWidget);
    expect(submitButton(), findsOneWidget);
  });

  testWidgets('confirming starts the cancellation request', (tester) async {
    await openReadyCancellationSheet(tester);

    await openConfirmDialog(tester);
    await tester.tap(find.text('ยืนยันยกเลิก'));
    await tester.pumpAndSettle();

    // ไม่มี bookingId จึงหยุดที่การตรวจก่อนส่ง ยืนยันว่าเดินเข้าขั้นส่งคำขอแล้ว
    expect(find.text('ไม่พบรายการเช่าสำหรับการยกเลิก'), findsOneWidget);
    expect(find.byType(RentalCancellationModal), findsOneWidget);
  });
}
