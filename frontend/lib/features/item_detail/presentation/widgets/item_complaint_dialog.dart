import 'package:flutter/material.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/widgets/app_dialog.dart';
import '../../../../core/widgets/app_illustrated_dialog.dart';
import '../../../../core/widgets/app_popup.dart';
import '../../data/datasources/item_complaint_remote_data_source.dart';

class ItemComplaintDialog extends StatefulWidget {
  const ItemComplaintDialog({
    super.key,
    required this.itemId,
    required this.reason,
    required this.dataSource,
  });

  final int itemId;
  final String reason;
  final ItemComplaintRemoteDataSource dataSource;

  @override
  State<ItemComplaintDialog> createState() => _ItemComplaintDialogState();
}

class _ItemComplaintDialogState extends State<ItemComplaintDialog> {
  final _form = GlobalKey<FormState>();
  final _controller = TextEditingController();
  bool _submitting = false;
  String? _submitError;

  // เก็บเหตุผลในรายละเอียดเพื่อให้เจ้าหน้าที่อ่านได้ผ่านระบบร้องเรียนเดิม
  String get _descriptionPrefix => 'เหตุผล: ${widget.reason}\n';
  int get _maxDetailsLength => 2000 - _descriptionPrefix.runes.length;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_submitting || !_form.currentState!.validate()) return;
    final description = '$_descriptionPrefix${_controller.text.trim()}';
    setState(() {
      _submitting = true;
      _submitError = null;
    });

    try {
      await widget.dataSource.submit(
        itemId: widget.itemId,
        description: description,
      );
    } on ItemComplaintException catch (error) {
      if (!mounted) return;
      setState(() {
        _submitError = userFriendlyErrorMessage(error.message);
        _submitting = false;
      });
      return;
    }

    if (mounted) Navigator.of(context).pop(true);
  }

  @override
  Widget build(BuildContext context) {
    const bodyStyle = AppDialog.bodyStyle;
    // ขอบช่องต้องเห็นได้แม้ยังไม่โฟกัส (contrast กับพื้นขาวราว 3:1)
    const fieldBorder = OutlineInputBorder(
      borderRadius: BorderRadius.all(Radius.circular(16)),
      borderSide: BorderSide(color: Color(0xFF9A90A8)),
    );

    return PopScope(
      canPop: !_submitting,
      child: AppDialog(
        title: 'รายละเอียดปัญหา',
        content: Form(
          key: _form,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              AppDialogInfoBox(icon: Icons.flag_rounded, title: widget.reason),
              const SizedBox(height: 16),
              TextFormField(
                controller: _controller,
                readOnly: _submitting,
                maxLength: _maxDetailsLength,
                minLines: 3,
                maxLines: 5,
                style: bodyStyle.copyWith(color: AppDialog.titleColor),
                decoration: InputDecoration(
                  hintText:
                      'อธิบายปัญหาอย่างน้อย 5 ตัวอักษร โดยเว้นข้อมูลส่วนตัว',
                  // สี hint ผ่านเกณฑ์ contrast 4.5:1 เพราะมีคำแนะนำเรื่องข้อมูลส่วนตัว
                  hintStyle: bodyStyle.copyWith(color: const Color(0xFF6E6480)),
                  errorMaxLines: 2,
                  filled: true,
                  fillColor: const Color(0xFFF7F5FA),
                  contentPadding: const EdgeInsets.all(14),
                  border: fieldBorder,
                  enabledBorder: fieldBorder,
                  focusedBorder: fieldBorder.copyWith(
                    borderSide: const BorderSide(
                      color: AppColors.primaryColor,
                      width: 1.5,
                    ),
                  ),
                ),
                validator: (value) {
                  final length = (value ?? '').trim().runes.length;
                  if (length < 5) {
                    return 'กรุณาระบุรายละเอียดอย่างน้อย 5 ตัวอักษร';
                  }
                  if (length > _maxDetailsLength) {
                    return 'กรุณาระบุรายละเอียดไม่เกิน $_maxDetailsLength ตัวอักษร';
                  }
                  return null;
                },
              ),
              if (_submitError case final error?) ...[
                const SizedBox(height: 4),
                AppDialogError(error),
              ],
            ],
          ),
        ),
        actions: AppDialogActions(
          cancelLabel: 'ยกเลิก',
          onCancel: _submitting ? null : () => Navigator.of(context).pop(),
          confirmLabel: _submitting ? 'กำลังส่งรายงาน…' : 'ส่งรายงาน',
          onConfirm: _submitting ? null : _submit,
        ),
      ),
    );
  }
}
