import 'package:flutter/material.dart';

import '../../../../core/theme/app_text_styles.dart';
import 'identity_widgets.dart';

class IdentitySubmissionDialog extends StatelessWidget {
  const IdentitySubmissionDialog.confirm({
    super.key,
    required bool hasVerifiedIdentity,
  }) : _hasVerifiedIdentity = hasVerifiedIdentity,
       _submitted = false;

  const IdentitySubmissionDialog.submitted({super.key})
    : _submitted = true,
      _hasVerifiedIdentity = false;

  final bool _submitted;
  final bool _hasVerifiedIdentity;

  @override
  Widget build(BuildContext context) {
    final accent = _submitted ? IdentityColors.success : IdentityColors.primary;
    final tint = _submitted ? const Color(0xFFE6F4EC) : IdentityColors.tint;
    final title = _submitted
        ? 'ส่งข้อมูลแล้ว'
        : 'ส่งข้อมูลให้เจ้าหน้าที่ตรวจสอบ?';
    final message = _submitted
        ? 'เจ้าหน้าที่จะตรวจสอบข้อมูลบัตรประชาชนและรูปหลักฐานของคุณ'
        : 'ตรวจให้แน่ใจว่าข้อมูลตรงกับบัตรประชาชนและรูปหลักฐานชัดเจน';
    final statusTitle = _submitted ? 'รอตรวจสอบ' : 'ระหว่างรอตรวจสอบ';
    final statusMessage = switch ((_submitted, _hasVerifiedIdentity)) {
      (true, _) => 'ติดตามผลได้จากหน้าข้อมูลบัตรประชาชน',
      (false, true) =>
        'ข้อมูลและสิทธิ์เดิมยังใช้ได้ตามปกติ ข้อมูลใหม่จะมีผลเมื่อได้รับอนุมัติ',
      (false, false) => 'ติดตามผลการตรวจสอบได้ที่หน้านี้',
    };
    final bodyStyle = AppTextStyles.bodyLarge.copyWith(
      color: IdentityColors.muted,
      fontSize: 14,
      height: 1.55,
    );
    final actionStyle = ButtonStyle(
      minimumSize: const WidgetStatePropertyAll(Size(0, 48)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      ),
      shape: const WidgetStatePropertyAll(
        RoundedRectangleBorder(
          borderRadius: BorderRadius.all(Radius.circular(14)),
        ),
      ),
      textStyle: WidgetStatePropertyAll(
        AppTextStyles.bodyLarge.copyWith(fontWeight: FontWeight.w600),
      ),
    );

    return AlertDialog(
      scrollable: true,
      constraints: const BoxConstraints(minWidth: 320, maxWidth: 380),
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 20),
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.all(Radius.circular(28)),
      ),
      icon: Center(
        child: Container(
          width: 64,
          height: 64,
          decoration: BoxDecoration(
            color: tint,
            borderRadius: BorderRadius.circular(20),
          ),
          child: Icon(
            _submitted ? Icons.check_rounded : Icons.badge_outlined,
            color: accent,
            size: 32,
          ),
        ),
      ),
      title: Text(title, textAlign: TextAlign.center),
      titleTextStyle: AppTextStyles.headingLarge.copyWith(
        color: IdentityColors.ink,
        fontSize: 21,
        height: 1.35,
      ),
      contentPadding: const EdgeInsets.fromLTRB(20, 10, 20, 0),
      content: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        spacing: 16,
        children: [
          Text(message, textAlign: TextAlign.center, style: bodyStyle),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: tint,
              borderRadius: BorderRadius.circular(14),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 10,
              children: [
                Icon(Icons.schedule_rounded, size: 20, color: accent),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    spacing: 2,
                    children: [
                      Text(
                        statusTitle,
                        style: bodyStyle.copyWith(
                          color: accent,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      Text(
                        statusMessage,
                        style: bodyStyle.copyWith(color: IdentityColors.ink),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
      actionsPadding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
      actions: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          spacing: 4,
          children: [
            FilledButton(
              style: actionStyle.copyWith(
                backgroundColor: const WidgetStatePropertyAll(
                  IdentityColors.primary,
                ),
                foregroundColor: const WidgetStatePropertyAll(Colors.white),
              ),
              onPressed: () => Navigator.pop(context, _submitted ? null : true),
              child: Text(_submitted ? 'เข้าใจแล้ว' : 'ยืนยันส่งข้อมูล'),
            ),
            if (!_submitted)
              TextButton(
                style: actionStyle.copyWith(
                  foregroundColor: const WidgetStatePropertyAll(
                    IdentityColors.ink,
                  ),
                ),
                onPressed: () => Navigator.pop(context, false),
                child: const Text('กลับไปแก้ไข'),
              ),
          ],
        ),
      ],
    );
  }
}
