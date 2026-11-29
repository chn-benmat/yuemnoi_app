import 'package:flutter/material.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/theme/app_text_styles.dart';
import '../../data/chat_rental_safety_preferences.dart';
import '../../domain/entities/chat_conversation.dart';

Future<void> showChatRentalSafetyReminder(
  BuildContext context, {
  required String accountId,
  required ChatParticipantRole role,
  ChatRentalSafetyPreferences preferences = const ChatRentalSafetyPreferences(),
}) async {
  if (await preferences.isHiddenToday(accountId, role) || !context.mounted) {
    return;
  }
  if (ModalRoute.of(context)?.isCurrent != true) return;

  final hideToday = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (_) => _ChatRentalSafetyDialog(role: role),
  );
  if (hideToday == true) await preferences.hideToday(accountId, role);
}

class _ChatRentalSafetyDialog extends StatefulWidget {
  const _ChatRentalSafetyDialog({required this.role});

  final ChatParticipantRole role;

  @override
  State<_ChatRentalSafetyDialog> createState() =>
      _ChatRentalSafetyDialogState();
}

class _ChatRentalSafetyDialogState extends State<_ChatRentalSafetyDialog> {
  bool _hideToday = false;

  @override
  Widget build(BuildContext context) {
    final (title, headerIcon, accent, tint, tips) = switch (widget.role) {
      ChatParticipantRole.owner => (
        'คำเตือนก่อนปล่อยเช่าอุปกรณ์',
        Icons.gpp_maybe_rounded,
        const Color(0xFF9F3B2A),
        const Color(0xFFFFE9E0),
        const [
          (
            Icons.photo_camera_outlined,
            'ถ่ายรูปสภาพอุปกรณ์และอุปกรณ์เสริมก่อนส่งมอบและหลังรับคืน',
          ),
          (
            Icons.forum_outlined,
            'ตกลงค่าเช่า วันคืน และเงื่อนไขกรณีเสียหายหรือสูญหายในแชท',
          ),
          (
            Icons.lock_outline_rounded,
            'หากชำระด้วยการโอน ให้เช็กยอดเงินเข้าจริงก่อนส่งมอบ และอย่าเปิดเผย OTP',
          ),
        ],
      ),
      ChatParticipantRole.renter => (
        'คำเตือนก่อนเช่าอุปกรณ์',
        Icons.gpp_good_rounded,
        AppColors.primaryColor,
        const Color(0xFFF0E3FF),
        const [
          (
            Icons.manage_search_rounded,
            'ตรวจสอบโปรไฟล์ผู้ปล่อยเช่า ค่าเช่า และเงื่อนไขก่อนจ่ายเงิน',
          ),
          (
            Icons.photo_camera_outlined,
            'ถ่ายรูปอุปกรณ์และตรวจสอบก่อนใช้งานทุกครั้ง',
          ),
          (
            Icons.lock_outline_rounded,
            'ระวังการเร่งให้โอนเงิน ลิงก์ชำระเงินแปลก ๆ และการขอรหัส OTP',
          ),
        ],
      ),
    };
    const ink = Color(0xFF292331);
    final bodyStyle = AppTextStyles.bodyLarge.copyWith(
      color: ink,
      fontSize: 14,
      height: 1.5,
    );

    return AlertDialog(
      scrollable: true,
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      clipBehavior: Clip.antiAlias,
      constraints: const BoxConstraints(minWidth: 280, maxWidth: 400),
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
      titlePadding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
      contentPadding: const EdgeInsets.fromLTRB(20, 20, 20, 0),
      actionsPadding: const EdgeInsets.fromLTRB(20, 6, 20, 16),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
      title: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: tint,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Row(
          spacing: 14,
          children: [
            Transform.rotate(
              angle: -0.13,
              child: Container(
                width: 46,
                height: 46,
                decoration: BoxDecoration(
                  color: accent,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Icon(headerIcon, color: Colors.white, size: 28),
              ),
            ),
            Expanded(
              child: Text(
                title,
                style: AppTextStyles.headingMedium.copyWith(
                  color: ink,
                  fontSize: 20,
                  fontWeight: FontWeight.w700,
                  height: 1.3,
                ),
              ),
            ),
          ],
        ),
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        spacing: 14,
        children: [
          for (final (icon, tip) in tips)
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 12,
              children: [
                Container(
                  width: 32,
                  height: 32,
                  decoration: BoxDecoration(
                    color: tint,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(icon, color: accent, size: 18),
                ),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Text(tip, style: bodyStyle),
                  ),
                ),
              ],
            ),
          Material(
            color: const Color(0xFFF5F3F7),
            borderRadius: BorderRadius.circular(14),
            clipBehavior: Clip.antiAlias,
            child: CheckboxListTile(
              contentPadding: const EdgeInsets.symmetric(horizontal: 4),
              controlAffinity: ListTileControlAffinity.leading,
              activeColor: AppColors.primaryColor,
              minTileHeight: 48,
              checkboxShape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(4),
              ),
              title: Text('ไม่ต้องแสดงอีกในวันนี้', style: bodyStyle),
              value: _hideToday,
              onChanged: (value) => setState(() => _hideToday = value ?? false),
            ),
          ),
        ],
      ),
      actions: [
        SizedBox(
          width: double.infinity,
          child: FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.primaryColor,
              foregroundColor: Colors.white,
              minimumSize: const Size(0, 50),
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(14),
              ),
              textStyle: AppTextStyles.bodyLarge.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
            onPressed: () => Navigator.of(context).pop(_hideToday),
            child: const Text('รับทราบ'),
          ),
        ),
      ],
    );
  }
}
