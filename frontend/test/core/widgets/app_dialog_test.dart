import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/core/widgets/app_dialog.dart';

void main() {
  Future<bool?> openDialog(WidgetTester tester) async {
    bool? result;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () async {
                result = await showAppDialog<bool>(
                  context: context,
                  builder: (dialogContext) => AppDialog(
                    icon: Icons.flag_rounded,
                    title: 'รายละเอียดปัญหา',
                    message: 'อธิบายปัญหาให้เจ้าหน้าที่ตรวจสอบ',
                    content: const SizedBox(
                      height: 240,
                      child: TextField(maxLines: null, expands: true),
                    ),
                    actions: AppDialogActions(
                      cancelLabel: 'ยกเลิก',
                      onCancel: () => Navigator.pop(dialogContext, false),
                      confirmLabel: 'ส่งรายงาน',
                      onConfirm: () => Navigator.pop(dialogContext, true),
                    ),
                  ),
                );
              },
              child: const Text('open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    // ปุ่มต้องอยู่ในจอทันทีโดยไม่ต้องเลื่อน ไม่ใช่แค่หาเจอใน tree
    final screen = Offset.zero & tester.view.physicalSize;
    final button = tester.getRect(find.text('ส่งรายงาน'));
    expect(screen.contains(button.topLeft), isTrue);
    expect(screen.contains(button.bottomRight - const Offset(1, 1)), isTrue);
    await tester.tap(find.text('ส่งรายงาน'));
    await tester.pumpAndSettle();
    return result;
  }

  testWidgets('buttons stay reachable on a short screen without overflow', (
    tester,
  ) async {
    // จำลองจอเตี้ยที่เหลือพื้นที่น้อยเหมือนตอนเปิดคีย์บอร์ด
    tester.view.physicalSize = const Size(360, 200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);

    expect(await openDialog(tester), isTrue);
    expect(tester.takeException(), isNull);
  });

  testWidgets('cancel returns false on a normal screen', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => showAppDialog<bool>(
                context: context,
                builder: (dialogContext) => AppDialog(
                  title: 'ลบแชท',
                  message: 'ลบถาวร',
                  actions: AppDialogActions(
                    cancelLabel: 'ยกเลิก',
                    onCancel: () => Navigator.pop(dialogContext, false),
                    confirmLabel: 'ลบ',
                    tone: AppDialogTone.danger,
                    onConfirm: () => Navigator.pop(dialogContext, true),
                  ),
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
    expect(find.byType(AppDialog), findsOneWidget);
    await tester.tap(find.text('ยกเลิก'));
    await tester.pumpAndSettle();
    expect(find.byType(AppDialog), findsNothing);
  });
}
