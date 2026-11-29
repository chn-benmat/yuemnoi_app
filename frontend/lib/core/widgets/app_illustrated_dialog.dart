import 'package:flutter/material.dart';

import '../constants/colors.dart';
import '../theme/app_text_styles.dart';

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

  static const barrierColor = Color(0x990E0720);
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
    const bodyStyle = TextStyle(
      color: Color(0xFF554A65),
      fontFamily: AppTextStyles.fontFamily,
      fontSize: 14,
      height: 1.5,
    );

    return AlertDialog(
      scrollable: true,
      constraints: const BoxConstraints(minWidth: 280, maxWidth: 388),
      insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 20),
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.all(Radius.circular(28)),
      ),
      titlePadding: const EdgeInsets.fromLTRB(24, 24, 24, 0),
      contentPadding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
      actionsPadding: const EdgeInsets.fromLTRB(24, 20, 24, 24),
      title: Text(
        title,
        textAlign: TextAlign.center,
        style: AppTextStyles.headingLarge.copyWith(
          color: const Color(0xFF241936),
          fontSize: 22,
        ),
      ),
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
          DecoratedBox(
            decoration: const BoxDecoration(
              color: Color(0xFFF7F1FE),
              borderRadius: BorderRadius.all(Radius.circular(16)),
            ),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  DecoratedBox(
                    decoration: const BoxDecoration(
                      color: Color(0xFFEADBF9),
                      borderRadius: BorderRadius.all(Radius.circular(10)),
                    ),
                    child: SizedBox.square(
                      dimension: 34,
                      child: Icon(
                        infoIcon,
                        size: 20,
                        color: AppColors.primaryColor,
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          infoTitle,
                          style: bodyStyle.copyWith(
                            color: const Color(0xFF4F266B),
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          infoMessage,
                          style: bodyStyle.copyWith(fontSize: 13),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
          if (errorMessage case final String error) ...[
            const SizedBox(height: 12),
            Semantics(
              liveRegion: true,
              child: Text(
                error,
                style: bodyStyle.copyWith(color: const Color(0xFFB42338)),
              ),
            ),
          ],
        ],
      ),
      actions: [actions],
    );
  }
}
