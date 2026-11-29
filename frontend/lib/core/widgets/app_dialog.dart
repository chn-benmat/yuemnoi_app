import 'package:flutter/material.dart';

import '../constants/colors.dart';
import '../theme/app_text_styles.dart';

/// โทนของปุ่มหลักใน popup
/// - [primary] ยืนยันทั่วไป (สีม่วงหลัก)
/// - [danger] การกระทำที่ย้อนกลับไม่ได้ เช่น ลบ หรือยกเลิกการเช่า
/// - [neutral] ปุ่มปิดหรือรับทราบ ที่ไม่ใช่การยืนยันสิ่งใด
enum AppDialogTone { primary, danger, neutral }

/// เปิด popup ด้วยพื้นหลังทึบสีเดียวกันทั้งแอป
Future<T?> showAppDialog<T>({
  required BuildContext context,
  required WidgetBuilder builder,
  bool barrierDismissible = true,
  bool useRootNavigator = true,
}) {
  return showDialog<T>(
    context: context,
    barrierDismissible: barrierDismissible,
    useRootNavigator: useRootNavigator,
    barrierColor: AppDialog.barrierColor,
    builder: builder,
  );
}

/// กรอบ popup มาตรฐานของแอป: พื้นขาว มุม 28 หัวข้อกลาง และปุ่มเต็มความกว้าง
/// ใช้แทน AlertDialog ตรง ๆ เพื่อให้ทุก popup หน้าตาเป็นชุดเดียวกัน
class AppDialog extends StatelessWidget {
  const AppDialog({
    super.key,
    required this.title,
    required this.actions,
    this.message,
    this.content,
    this.icon,
    this.iconColor = AppColors.primaryColor,
  });

  final String title;

  /// ข้อความอธิบายแบบจัดกลาง แสดงก่อน [content]
  final String? message;

  /// เนื้อหาเพิ่มเติม เช่น ช่องกรอกหรือรายการตัวเลือก
  final Widget? content;

  /// ปกติใช้ [AppDialogActions]
  final Widget actions;

  final IconData? icon;
  final Color iconColor;

  static const barrierColor = Color(0x990E0720);
  static const titleColor = Color(0xFF241936);
  static const errorColor = Color(0xFFB42338);
  static const softSurface = Color(0xFFF7F1FE);
  static const bodyStyle = TextStyle(
    color: Color(0xFF554A65),
    fontFamily: AppTextStyles.fontFamily,
    fontSize: 14,
    height: 1.5,
  );
  static const actionStyle = ButtonStyle(
    minimumSize: WidgetStatePropertyAll(Size(0, 50)),
    padding: WidgetStatePropertyAll(
      EdgeInsets.symmetric(horizontal: 10, vertical: 12),
    ),
    textStyle: WidgetStatePropertyAll(
      TextStyle(
        fontFamily: AppTextStyles.fontFamily,
        fontWeight: FontWeight.w600,
        fontSize: 14,
      ),
    ),
    shape: WidgetStatePropertyAll(
      RoundedRectangleBorder(
        borderRadius: BorderRadius.all(Radius.circular(16)),
      ),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final body = <Widget>[
      if (message case final String text)
        Text(text, textAlign: TextAlign.center, style: bodyStyle),
      if (message != null && content != null) const SizedBox(height: 16),
      if (content case final Widget extra) extra,
    ];

    return AlertDialog(
      scrollable: true,
      constraints: const BoxConstraints(minWidth: 280, maxWidth: 388),
      insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 20),
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.all(Radius.circular(28)),
      ),
      iconPadding: const EdgeInsets.fromLTRB(24, 24, 24, 0),
      titlePadding: EdgeInsets.fromLTRB(24, icon == null ? 24 : 14, 24, 0),
      contentPadding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
      actionsPadding: const EdgeInsets.fromLTRB(24, 20, 24, 24),
      icon: icon == null
          ? null
          : DecoratedBox(
              decoration: BoxDecoration(
                color: iconColor.withValues(alpha: 0.12),
                shape: BoxShape.circle,
              ),
              child: SizedBox.square(
                dimension: 56,
                child: Icon(icon, size: 28, color: iconColor),
              ),
            ),
      title: Text(
        title,
        textAlign: TextAlign.center,
        style: AppTextStyles.headingLarge.copyWith(
          color: titleColor,
          fontSize: 22,
        ),
      ),
      content: body.isEmpty
          ? null
          : Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: body,
            ),
      // ปุ่มอยู่ช่อง actions จึงค้างอยู่ล่างกรอบเสมอ ส่วน title/content หดและเลื่อนแทน
      // บนจอเตี้ยที่เปิดคีย์บอร์ดปุ่มจึงยังกดได้ (มีเทสต์ใน app_dialog_test.dart)
      actions: [actions],
    );
  }
}

/// ปุ่มคู่มาตรฐาน: ปุ่มรอง (ซ้าย) กับปุ่มหลักที่กว้างกว่า (ขวา)
/// ถ้าไม่ส่ง [cancelLabel] จะเหลือปุ่มหลักปุ่มเดียวเต็มความกว้าง
/// ส่ง onPressed เป็น null เพื่อปิดปุ่มระหว่างรอคำตอบจากระบบ
class AppDialogActions extends StatelessWidget {
  const AppDialogActions({
    super.key,
    required this.confirmLabel,
    required this.onConfirm,
    this.cancelLabel,
    this.onCancel,
    this.tone = AppDialogTone.primary,
    this.confirmKey,
    this.cancelKey,
  });

  final String confirmLabel;
  final VoidCallback? onConfirm;
  final String? cancelLabel;
  final VoidCallback? onCancel;
  final AppDialogTone tone;
  final Key? confirmKey;
  final Key? cancelKey;

  static final _secondaryStyle = AppDialog.actionStyle.merge(
    TextButton.styleFrom(
      backgroundColor: const Color(0xFFF1ECF6),
      foregroundColor: const Color(0xFF4F266B),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final confirm = tone == AppDialogTone.neutral
        ? TextButton(
            key: confirmKey,
            onPressed: onConfirm,
            style: _secondaryStyle,
            child: Text(confirmLabel, textAlign: TextAlign.center),
          )
        : FilledButton(
            key: confirmKey,
            onPressed: onConfirm,
            style: AppDialog.actionStyle.merge(
              FilledButton.styleFrom(
                backgroundColor: tone == AppDialogTone.danger
                    ? AppDialog.errorColor
                    : AppColors.primaryColor,
                foregroundColor: Colors.white,
                disabledBackgroundColor: const Color(0xFFF1ECF6),
                disabledForegroundColor: const Color(0xFF4F266B),
              ),
            ),
            child: Text(confirmLabel, textAlign: TextAlign.center),
          );

    final cancel = cancelLabel;
    if (cancel == null) return SizedBox(width: double.infinity, child: confirm);

    return Row(
      children: [
        Expanded(
          child: TextButton(
            key: cancelKey,
            onPressed: onCancel,
            style: _secondaryStyle,
            child: Text(cancel, textAlign: TextAlign.center),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(flex: 2, child: confirm),
      ],
    );
  }
}
