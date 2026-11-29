import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../../../../../core/constants/colors.dart';
import '../../../../../core/navigation/app_routes.dart';
import '../../../../../core/theme/app_text_styles.dart';
import '../../../../../core/widgets/app_illustrated_dialog.dart';
import '../../../../../core/widgets/app_popup.dart';
import '../../../../auth/presentation/bloc/auth_bloc.dart';
import '../../../../auth/presentation/bloc/auth_event.dart';
import '../../../../auth/presentation/bloc/auth_state.dart';
import '../../widgets/account/change_account_widgets.dart';

class ChangeAccountScreen extends StatelessWidget {
  const ChangeAccountScreen({super.key});

  Future<void> _showDeleteAccountDialog(BuildContext context) async {
    final bloc = context.read<AuthBloc>();
    final deleted = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      barrierColor: AppIllustratedDialog.barrierColor,
      builder: (ctx) => BlocConsumer<AuthBloc, AuthState>(
        bloc: bloc,
        buildWhen: (_, state) =>
            state is AccountDeletionLoading || state is AccountDeletionFailure,
        listenWhen: (_, state) => state is AccountDeletionScheduled,
        listener: (_, _) => Navigator.of(ctx).pop(true),
        builder: (context, state) {
          final isSubmitting = state is AccountDeletionLoading;
          return PopScope(
            canPop: !isSubmitting,
            child: _DeleteAccountDialog(
              isSubmitting: isSubmitting,
              errorMessage: state is AccountDeletionFailure
                  ? userFriendlyErrorMessage(state.message)
                  : null,
              onCancel: () => Navigator.pop(ctx),
              onConfirm: () => bloc.add(const AuthAccountDeletionRequested()),
            ),
          );
        },
      ),
    );
    if (deleted != true || !context.mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(const SnackBar(content: Text('ตั้งเวลาลบบัญชีแล้ว')));
    AppRoutes.goToLogin(context);
  }

  // ─── Build ───────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF7F7F9),
      appBar: AppBar(
        backgroundColor: AppColors.primaryColor,
        foregroundColor: Colors.white,
        leading: const BackButton(),
        title: const Text(
          'ศูนย์ความเป็นส่วนตัว',
          style: TextStyle(
            fontFamily: AppTextStyles.fontFamily,
            fontWeight: FontWeight.bold,
            fontSize: 18,
          ),
        ),
        centerTitle: true,
        elevation: 0,
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 32),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _buildSectionHeader('บัญชีและความปลอดภัย'),
            _buildCardGroup([
              AccountSecurityItem(
                icon: Icons.lock_outline_rounded,
                iconBgColor: const Color(0xFFF3E8FF),
                iconColor: AppColors.primaryColor,
                title: 'เปลี่ยนรหัสผ่าน',
                subtitle: 'อัปเดตรหัสผ่านของคุณเพื่อความปลอดภัย',
                onTap: () => AppRoutes.openProfileChangePassword(context),
              ),
            ]),

            const SizedBox(height: 20),
            _buildSectionHeader('การจัดการบัญชี'),
            _buildCardGroup([
              AccountSecurityItem(
                icon: Icons.delete_outline_rounded,
                iconBgColor: const Color(0xFFFEE2E2),
                iconColor: Colors.red.shade700,
                title: 'ลบบัญชีผู้ใช้',
                subtitle: 'ซ่อนโปรไฟล์และตั้งเวลาลบบัญชีถาวร',
                isDanger: true,
                onTap: () => _showDeleteAccountDialog(context),
              ),
            ]),
          ],
        ),
      ),
    );
  }

  Widget _buildSectionHeader(String title) {
    return Padding(
      padding: const EdgeInsets.only(left: 4, bottom: 8),
      child: Text(
        title,
        style: const TextStyle(
          fontFamily: AppTextStyles.fontFamily,
          fontSize: 13,
          fontWeight: FontWeight.bold,
          color: Color(0xFF6B7280),
        ),
      ),
    );
  }

  Widget _buildCardGroup(List<Widget> children) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(20),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.04),
            blurRadius: 10,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      child: Column(mainAxisSize: MainAxisSize.min, children: children),
    );
  }
}

class _DeleteAccountDialog extends StatelessWidget {
  const _DeleteAccountDialog({
    required this.isSubmitting,
    required this.errorMessage,
    required this.onCancel,
    required this.onConfirm,
  });

  final bool isSubmitting;
  final String? errorMessage;
  final VoidCallback onCancel;
  final VoidCallback onConfirm;

  @override
  Widget build(BuildContext context) {
    const dangerColor = Color(0xFFB42338);
    const loadingColor = Color(0xFF862740);

    return AppIllustratedDialog(
      title: 'ลบบัญชีผู้ใช้',
      imageAsset: 'assets/images/yuemnoi_crying.png',
      message:
          'โปรไฟล์และประกาศจะถูกซ่อนทันที\n'
          'บัญชีจะถูกลบถาวรเมื่อครบ 30 วัน',
      infoIcon: Icons.history_rounded,
      infoTitle: 'กู้คืนได้ภายใน 30 วัน',
      infoMessage: 'เข้าสู่ระบบอีกครั้ง แล้วกดยืนยันการกู้คืน',
      errorMessage: errorMessage,
      actions: Row(
        children: [
          Expanded(
            child: TextButton(
              onPressed: isSubmitting ? null : onCancel,
              style: AppIllustratedDialog.actionStyle.merge(
                TextButton.styleFrom(
                  backgroundColor: const Color(0xFFF1ECF6),
                  foregroundColor: const Color(0xFF4F266B),
                ),
              ),
              child: const Text('ยกเลิก', textAlign: TextAlign.center),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            flex: 2,
            child: FilledButton.icon(
              onPressed: isSubmitting ? null : onConfirm,
              style: AppIllustratedDialog.actionStyle.merge(
                FilledButton.styleFrom(
                  backgroundColor: dangerColor,
                  foregroundColor: Colors.white,
                  disabledBackgroundColor: const Color(0xFFF9E4E8),
                  disabledForegroundColor: loadingColor,
                ),
              ),
              icon: isSubmitting
                  ? const SizedBox.square(
                      dimension: 14,
                      child: CircularProgressIndicator(
                        color: loadingColor,
                        strokeWidth: 2,
                      ),
                    )
                  : null,
              label: Text(
                isSubmitting ? 'กำลังส่งคำขอ…' : 'ลบบัญชี',
                textAlign: TextAlign.center,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
