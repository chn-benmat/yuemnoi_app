import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/core/models/rental_penalty_terms.dart';
import 'package:frontend/features/rental_return/domain/entities/rental_return_session.dart';
import 'package:frontend/features/rental_return/presentation/widgets/return_penalty_dialog.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:qr_flutter/qr_flutter.dart';

RentalReturnSession _session({
  required Duration sinceDue,
  int lateFee = 150,
  RentalReturnPenaltyReport? report,
}) {
  final now = DateTime.now();
  return RentalReturnSession(
    rentalId: 7,
    itemName: 'กล้อง',
    itemImageUrl: '',
    category: '',
    renterId: 'r',
    renterName: 'ผู้เช่า',
    lenderId: 'l',
    lenderName: 'ร้าน',
    lenderPhone: '',
    startAt: now.subtract(const Duration(days: 1)),
    endAt: now.subtract(sinceDue),
    pickupLocation: '',
    totalPrice: 100,
    depositAmount: 0,
    penaltyTerms: RentalPenaltyTerms(lateReturnFee: lateFee),
    penaltyReport: report,
  );
}

void main() {
  setUpAll(() => initializeDateFormatting('th'));

  test('ต้องเก็บค่าปรับเฉพาะเมื่อคืนเกินกำหนดและมีค่าปรับ', () {
    expect(
      LateReturnPaymentDialog.isRequired(
        _session(sinceDue: const Duration(hours: 2)),
      ),
      isTrue,
    );
    expect(
      LateReturnPaymentDialog.isRequired(
        _session(sinceDue: const Duration(hours: -2)),
      ),
      isFalse,
    );
    expect(
      LateReturnPaymentDialog.isRequired(
        _session(sinceDue: const Duration(hours: 2), lateFee: 0),
      ),
      isFalse,
    );
  });

  testWidgets('บันทึกรายงานคืนช้า แสดง QR แล้วยืนยันรับคืนได้', (tester) async {
    final saved = <({bool damaged, bool late, String details})>[];
    bool? result;

    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async {
              result = await LateReturnPaymentDialog.show(
                context,
                session: _session(sinceDue: const Duration(hours: 3)),
                onSave:
                    ({
                      required bool damaged,
                      required bool late,
                      required String details,
                    }) async {
                      saved.add((
                        damaged: damaged,
                        late: late,
                        details: details,
                      ));
                      return const RentalReturnPenaltyReport(
                        damaged: false,
                        late: true,
                        details: '',
                        amountSatang: 15000,
                      );
                    },
                onLoadQr: () async => '00020101021129370016A000000677010111',
              );
            },
            child: const Text('open'),
          ),
        ),
      ),
    );

    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    expect(saved.single, (damaged: false, late: true, details: ''));
    expect(find.text('ชำระค่าปรับคืนเกินกำหนด'), findsOneWidget);
    expect(find.text('150 บาท', findRichText: true), findsOneWidget);
    expect(find.byType(QrImageView), findsOneWidget);

    await tester.ensureVisible(find.text('ยืนยันรับคืนสินค้า'));
    await tester.tap(find.text('ยืนยันรับคืนสินค้า'));
    await tester.pumpAndSettle();
    expect(result, isTrue);
  });

  testWidgets('สร้าง QR ไม่สำเร็จจะไม่ยืนยันรับคืนและลองใหม่ได้', (
    tester,
  ) async {
    var attempts = 0;
    bool? result;

    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async {
              result = await LateReturnPaymentDialog.show(
                context,
                session: _session(
                  sinceDue: const Duration(hours: 3),
                  report: const RentalReturnPenaltyReport(
                    damaged: false,
                    late: true,
                    details: '',
                    amountSatang: 15000,
                  ),
                ),
                onSave:
                    ({
                      required bool damaged,
                      required bool late,
                      required String details,
                    }) => throw UnimplementedError(),
                onLoadQr: () async {
                  attempts++;
                  throw const RentalReturnPenaltyException(
                    'กรุณาตั้งค่าบัญชีพร้อมเพย์',
                    needsPromptPay: true,
                  );
                },
              );
            },
            child: const Text('open'),
          ),
        ),
      ),
    );

    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    expect(find.text('กรุณาตั้งค่าบัญชีพร้อมเพย์'), findsOneWidget);
    expect(find.text('ตั้งค่าพร้อมเพย์'), findsOneWidget);
    expect(find.text('ยืนยันรับคืนสินค้า'), findsNothing);

    await tester.tap(find.text('ลองอีกครั้ง'));
    await tester.pumpAndSettle();
    expect(attempts, 2);

    await tester.tap(find.text('ปิด'));
    await tester.pumpAndSettle();
    expect(result, isFalse);
  });
}
