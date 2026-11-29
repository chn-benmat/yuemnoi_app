import 'package:flutter/material.dart';

import '../constants/colors.dart';
import 'app_dialog.dart';

/// popup แบบมีภาพประกอบและกล่องข้อมูล ใช้กรอบเดียวกับ [AppDialog]
class AppIllustratedDialog extends StatelessWidget {
  const AppIllustratedDialog({
    super.key,
    required this.title,
    required this.imageAsset,
    required this.message,
    required this.infoIcon,
    required this.infoTitle,
    required this.infoMessage,
    required this.actions,
    this.errorMessage,
  });

  final String title;
  final String imageAsset;
  final String message;
  final IconData infoIcon;
  final String infoTitle;
  final String infoMessage;
  final Widget actions;
  final String? errorMessage;

  static const barrierColor = AppDialog.barrierColor;
  static const actionStyle = AppDialog.actionStyle;

  @override
  Widget build(BuildContext context) {
    const bodyStyle = AppDialog.bodyStyle;

    return AppDialog(
      title: title,
      actions: actions,
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Center(
            child: DecoratedBox(
              decoration: const BoxDecoration(
                shape: BoxShape.circle,
                gradient: RadialGradient(
                  colors: [Color(0xFFEBD9FC), Color(0xFFF7F0FF)],
                ),
              ),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Image.asset(
                  imageAsset,
                  width: 96,
                  height: 96,
                  fit: BoxFit.contain,
                  excludeFromSemantics: true,
                ),
              ),
            ),
          ),
          const SizedBox(height: 14),
          Text(message, textAlign: TextAlign.center, style: bodyStyle),
          const SizedBox(height: 16),
          AppDialogInfoBox(
            icon: infoIcon,
            title: infoTitle,
            message: infoMessage,
          ),
          if (errorMessage case final String error) ...[
            const SizedBox(height: 12),
            AppDialogError(error),
          ],
        ],
      ),
    );
  }
}

/// กล่องข้อมูลสีม่วงอ่อนพร้อมไอคอน ใช้ใน popup เพื่อเน้นข้อมูลสำคัญ
class AppDialogInfoBox extends StatelessWidget {
  const AppDialogInfoBox({
    super.key,
    required this.icon,
    required this.title,
    this.message,
    this.iconColor = AppColors.primaryColor,
  });

  final IconData icon;
  final String title;
  final String? message;
  final Color iconColor;

  @override
  Widget build(BuildContext context) {
    const bodyStyle = AppDialog.bodyStyle;
    return DecoratedBox(
      decoration: const BoxDecoration(
        color: AppDialog.softSurface,
        borderRadius: BorderRadius.all(Radius.circular(16)),
      ),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          crossAxisAlignment: message == null
              ? CrossAxisAlignment.center
              : CrossAxisAlignment.start,
          children: [
            DecoratedBox(
              decoration: const BoxDecoration(
                color: Color(0xFFEADBF9),
                borderRadius: BorderRadius.all(Radius.circular(10)),
              ),
              child: SizedBox.square(
                dimension: 34,
                child: Icon(icon, size: 20, color: iconColor),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: bodyStyle.copyWith(
                      color: const Color(0xFF4F266B),
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  if (message case final String text) ...[
                    const SizedBox(height: 2),
                    Text(text, style: bodyStyle.copyWith(fontSize: 13)),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// ข้อความผิดพลาดใน popup ที่ screen reader อ่านทันทีเมื่อแสดง
class AppDialogError extends StatelessWidget {
  const AppDialogError(this.message, {super.key});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Text(
        message,
        style: AppDialog.bodyStyle.copyWith(color: AppDialog.errorColor),
      ),
    );
  }
}
