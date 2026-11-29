import 'package:flutter/material.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/widgets/app_dialog.dart';
import '../../domain/rental_verification.dart';

enum RentalVerificationStep { idCard, contactPhone }

Future<RentalVerificationStep?> showRentalVerificationDialog(
  BuildContext context, {
  required RentalVerification verification,
  required String action,
}) {
  return showAppDialog<RentalVerificationStep>(
    context: context,
    builder: (dialogContext) => AppDialog(
      icon: Icons.verified_user_outlined,
      title: 'ยืนยันข้อมูลก่อน$action',
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!verification.idCardApproved)
            _VerificationStepTile(
              icon: Icons.badge_outlined,
              title: verification.identityPending
                  ? 'บัตรประชาชนอยู่ระหว่างตรวจสอบ'
                  : 'ยืนยันบัตรประชาชน',
              subtitle: verification.identityPending
                  ? 'รอเจ้าหน้าที่อนุมัติ'
                  : 'ส่งข้อมูลให้เจ้าหน้าที่ตรวจสอบ',
              onTap: () =>
                  Navigator.pop(dialogContext, RentalVerificationStep.idCard),
            ),
          if (!verification.idCardApproved && !verification.contactPhoneSaved)
            const SizedBox(height: 10),
          if (!verification.contactPhoneSaved)
            _VerificationStepTile(
              icon: Icons.phone_outlined,
              title: 'เพิ่มเบอร์โทรศัพท์',
              subtitle: 'บันทึกเบอร์ในข้อมูลติดต่อของคุณ',
              onTap: () => Navigator.pop(
                dialogContext,
                RentalVerificationStep.contactPhone,
              ),
            ),
        ],
      ),
      actions: AppDialogActions(
        confirmLabel: 'ปิด',
        tone: AppDialogTone.neutral,
        onConfirm: () => Navigator.pop(dialogContext),
      ),
    ),
  );
}

class _VerificationStepTile extends StatelessWidget {
  const _VerificationStepTile({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppDialog.softSurface,
      borderRadius: const BorderRadius.all(Radius.circular(16)),
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        onTap: onTap,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12),
        leading: Icon(icon, color: AppColors.primaryColor),
        title: Text(
          title,
          style: AppDialog.bodyStyle.copyWith(
            color: const Color(0xFF4F266B),
            fontWeight: FontWeight.w600,
          ),
        ),
        subtitle: Text(
          subtitle,
          style: AppDialog.bodyStyle.copyWith(fontSize: 13),
        ),
        trailing: const Icon(Icons.chevron_right, color: Color(0xFF4F266B)),
      ),
    );
  }
}
