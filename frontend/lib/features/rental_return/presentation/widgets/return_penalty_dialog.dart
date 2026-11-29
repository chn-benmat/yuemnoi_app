import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:qr_flutter/qr_flutter.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/navigation/app_routes.dart';
import '../../../../core/theme/app_text_styles.dart';
import '../../domain/entities/rental_return_session.dart';

const _ink = Color(0xFF1E2022);
const _muted = Color(0xFF64748B);
const _line = Color(0xFFE2E8F0);
const _warn = Color(0xFFF97316);
const _danger = Color(0xFFDC2626);

TextStyle _style(
  double size, {
  FontWeight weight = FontWeight.w400,
  Color color = _ink,
  double? height,
}) => TextStyle(
  fontFamily: AppTextStyles.fontFamily,
  fontSize: size,
  fontWeight: weight,
  color: color,
  height: height,
);

class ReturnPenaltyDialog extends StatefulWidget {
  const ReturnPenaltyDialog({
    super.key,
    required this.session,
    required this.onSave,
    required this.onLoadQr,
  });

  final RentalReturnSession session;
  final Future<RentalReturnPenaltyReport> Function({
    required bool damaged,
    required bool late,
    required String details,
  })
  onSave;
  final Future<String> Function() onLoadQr;

  @override
  State<ReturnPenaltyDialog> createState() => _ReturnPenaltyDialogState();
}

class _ReturnPenaltyDialogState extends State<ReturnPenaltyDialog> {
  final _formKey = GlobalKey<FormState>();
  final _details = TextEditingController();
  late RentalReturnPenaltyReport? _report = widget.session.penaltyReport;
  bool _damaged = true;
  bool _late = false;
  bool _busy = false;
  bool _needsPromptPay = false;
  String? _error;
  String? _qr;

  bool get _canReportLate =>
      widget.session.isOverdue && widget.session.penaltyTerms.lateReturnFee > 0;

  @override
  void dispose() {
    _details.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _needsPromptPay = false;
    });
    try {
      await action();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        if (error is RentalReturnPenaltyException) {
          _error = error.message;
          _needsPromptPay = error.needsPromptPay;
        } else {
          _error = error is StateError
              ? error.message
              : 'ดำเนินการไม่สำเร็จ กรุณาลองอีกครั้ง';
        }
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _save() {
    if (!_formKey.currentState!.validate()) return;
    FocusScope.of(context).unfocus();
    _run(() async {
      final report = await widget.onSave(
        damaged: _damaged,
        late: _late,
        details: _details.text.trim(),
      );
      if (!mounted) return;
      setState(() => _report = report);
      if (report.amountSatang > 0) await _loadQr();
    });
  }

  Future<void> _loadQr() async {
    final qr = await widget.onLoadQr();
    if (mounted) setState(() => _qr = qr);
  }

  @override
  Widget build(BuildContext context) {
    final terms = widget.session.penaltyTerms;
    final format = NumberFormat.decimalPattern('th');
    final pendingAmount =
        (_damaged ? terms.damageFee : 0) + (_late ? terms.lateReturnFee : 0);
    final report = _report;
    final isPayment = _qr != null;

    return PopScope(
      canPop: !_busy,
      child: Dialog(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 380),
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(22, 26, 22, 20),
            child: Form(
              key: _formKey,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _Header(
                    isPayment: isPayment,
                    itemName: widget.session.itemName,
                  ),
                  const SizedBox(height: 20),
                  if (report == null) ...[
                    if (_canReportLate) ...[
                      const _SectionLabel('เกิดอะไรขึ้นบ้าง?'),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          Expanded(
                            child: _IssueChip(
                              icon: Icons.heart_broken_rounded,
                              label: 'สินค้าชำรุด',
                              fee: format.format(terms.damageFee),
                              selected: _damaged,
                              onTap: _busy
                                  ? null
                                  : () => setState(() => _damaged = !_damaged),
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: _IssueChip(
                              icon: Icons.schedule_rounded,
                              label: 'คืนเกินกำหนด',
                              fee: format.format(terms.lateReturnFee),
                              selected: _late,
                              onTap: _busy
                                  ? null
                                  : () => setState(() => _late = !_late),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 16),
                    ],
                    if (_damaged && terms.damageTerms.isNotEmpty) ...[
                      _TermsNote(text: terms.damageTerms),
                      const SizedBox(height: 16),
                    ],
                    _SectionLabel(
                      _damaged
                          ? 'ชำรุดตรงไหน เล่าให้ฟังหน่อย'
                          : 'รายละเอียดเพิ่มเติม',
                    ),
                    const SizedBox(height: 8),
                    TextFormField(
                      controller: _details,
                      enabled: !_busy,
                      minLines: 3,
                      maxLines: 5,
                      maxLength: 2000,
                      style: _style(14, height: 1.4),
                      decoration: InputDecoration(
                        hintText: _damaged
                            ? 'เช่น จอมีรอยร้าวมุมขวาบน, ปุ่มกดไม่ติด'
                            : 'ระบุรายละเอียดเพิ่มเติม (ถ้ามี)',
                        hintStyle: _style(13, color: AppColors.hintTextColor),
                        counterStyle: _style(11, color: _muted),
                        filled: true,
                        fillColor: AppColors.bgFieldColor,
                        contentPadding: const EdgeInsets.all(14),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(16),
                          borderSide: BorderSide.none,
                        ),
                        focusedBorder: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(16),
                          borderSide: const BorderSide(
                            color: AppColors.primaryColor,
                            width: 1.5,
                          ),
                        ),
                        errorBorder: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(16),
                          borderSide: const BorderSide(color: _danger),
                        ),
                      ),
                      validator: (value) =>
                          _damaged && (value ?? '').trim().isEmpty
                          ? 'กรุณาระบุว่าสินค้าชำรุดตรงไหน'
                          : null,
                    ),
                    const SizedBox(height: 4),
                    _FeeCard(
                      label: 'ค่าปรับตามเงื่อนไข',
                      amount: format.format(pendingAmount),
                    ),
                  ] else
                    _ReportCard(report: report),
                  if (_qr case final qr?) ...[
                    const SizedBox(height: 18),
                    _PromptPayQr(data: qr),
                  ],
                  if (_error case final error?) ...[
                    const SizedBox(height: 14),
                    _ErrorNote(
                      message: error,
                      action: _needsPromptPay
                          ? const _PromptPaySetupButton()
                          : null,
                    ),
                  ],
                  const SizedBox(height: 20),
                  _Actions(
                    busy: _busy,
                    primaryLabel: report == null
                        ? 'บันทึกรายงาน'
                        : report.amountSatang > 0 && _qr == null && !_busy
                        ? 'เรียกเก็บค่าปรับ'
                        : null,
                    primaryEnabled: report == null
                        ? !_busy && (_damaged || _late)
                        : true,
                    onPrimary: report == null ? _save : () => _run(_loadQr),
                    closeLabel: isPayment ? 'เสร็จสิ้น' : 'ปิด',
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// popup เรียกเก็บค่าปรับคืนเกินกำหนดก่อนร้านค้ายืนยันรับคืนสินค้า
/// คืนค่า true เมื่อร้านค้ากดยืนยันรับคืนหลังผู้เช่าสแกนจ่ายแล้ว
class LateReturnPaymentDialog extends StatefulWidget {
  const LateReturnPaymentDialog({
    super.key,
    required this.session,
    required this.onSave,
    required this.onLoadQr,
  });

  final RentalReturnSession session;
  final Future<RentalReturnPenaltyReport> Function({
    required bool damaged,
    required bool late,
    required String details,
  })
  onSave;
  final Future<String> Function() onLoadQr;

  /// ต้องเรียกเก็บค่าปรับก่อนยืนยันรับคืนหรือไม่
  static bool isRequired(RentalReturnSession session) {
    final report = session.penaltyReport;
    if (report != null) return report.late && report.amountSatang > 0;
    return session.isOverdue && session.penaltyTerms.lateReturnFee > 0;
  }

  static Future<bool> show(
    BuildContext context, {
    required RentalReturnSession session,
    required Future<RentalReturnPenaltyReport> Function({
      required bool damaged,
      required bool late,
      required String details,
    })
    onSave,
    required Future<String> Function() onLoadQr,
  }) async =>
      await showDialog<bool>(
        context: context,
        barrierDismissible: false,
        builder: (_) => LateReturnPaymentDialog(
          session: session,
          onSave: onSave,
          onLoadQr: onLoadQr,
        ),
      ) ??
      false;

  @override
  State<LateReturnPaymentDialog> createState() =>
      _LateReturnPaymentDialogState();
}

class _LateReturnPaymentDialogState extends State<LateReturnPaymentDialog> {
  late RentalReturnPenaltyReport? _report = widget.session.penaltyReport;
  bool _busy = false;
  bool _needsPromptPay = false;
  String? _error;
  String? _qr;

  @override
  void initState() {
    super.initState();
    _prepare();
  }

  // ยังไม่มีรายงานให้บันทึกเป็น "คืนเกินกำหนด" ก่อน เพื่อให้ server คิดยอดและออก QR
  Future<void> _prepare() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _needsPromptPay = false;
    });
    try {
      final report = _report ??= await widget.onSave(
        damaged: false,
        late: true,
        details: '',
      );
      if (report.amountSatang > 0) {
        final qr = await widget.onLoadQr();
        if (mounted) setState(() => _qr = qr);
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        if (error is RentalReturnPenaltyException) {
          _error = error.message;
          _needsPromptPay = error.needsPromptPay;
        } else {
          _error = error is StateError
              ? error.message
              : 'สร้าง QR ไม่สำเร็จ กรุณาลองอีกครั้ง';
        }
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final session = widget.session;
    final report = _report;
    final amount = report != null
        ? report.formattedAmount
        : NumberFormat.decimalPattern(
            'th',
          ).format(session.penaltyTerms.lateReturnFee);
    final ready = _qr != null || (report != null && report.amountSatang == 0);

    return PopScope(
      canPop: !_busy,
      child: Dialog(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 380),
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(22, 26, 22, 20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _Header(
                  isPayment: true,
                  itemName: session.itemName,
                  title: 'ชำระค่าปรับคืนเกินกำหนด',
                ),
                const SizedBox(height: 16),
                _OverdueNote(
                  text:
                      'กำหนดคืน ${session.endAtFormatted}\n${session.remainingDurationText}',
                ),
                const SizedBox(height: 12),
                _FeeCard(
                  label: report != null && report.damaged
                      ? 'ค่าปรับชำรุดและคืนช้า'
                      : 'ค่าปรับคืนเกินกำหนด',
                  amount: amount,
                ),
                if (_qr case final qr?) ...[
                  const SizedBox(height: 18),
                  _PromptPayQr(data: qr),
                ] else if (_busy) ...[
                  const SizedBox(height: 18),
                  const SizedBox(
                    height: 216,
                    child: Center(
                      child: CircularProgressIndicator(
                        color: AppColors.primaryColor,
                      ),
                    ),
                  ),
                ],
                if (_error case final error?) ...[
                  const SizedBox(height: 14),
                  _ErrorNote(
                    message: error,
                    action: _needsPromptPay
                        ? const _PromptPaySetupButton()
                        : null,
                  ),
                ],
                const SizedBox(height: 20),
                _Actions(
                  busy: _busy,
                  primaryLabel: ready ? 'ยืนยันรับคืนสินค้า' : 'ลองอีกครั้ง',
                  primaryEnabled: true,
                  onPrimary: ready
                      ? () => Navigator.of(context).pop(true)
                      : _prepare,
                  closeLabel: 'ปิด',
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _OverdueNote extends StatelessWidget {
  const _OverdueNote({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(12),
    decoration: BoxDecoration(
      color: const Color(0xFFFFF7ED),
      borderRadius: BorderRadius.circular(14),
      border: Border.all(color: const Color(0xFFFED7AA)),
    ),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Icon(Icons.schedule_rounded, size: 18, color: _warn),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            text,
            style: _style(12.5, color: const Color(0xFF9A3412), height: 1.45),
          ),
        ),
      ],
    ),
  );
}

class _PromptPayQr extends StatelessWidget {
  const _PromptPayQr({required this.data});

  final String data;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      Container(
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(22),
          border: Border.all(
            color: AppColors.primaryColor.withValues(alpha: 0.25),
            width: 2,
          ),
        ),
        child: SizedBox.square(
          dimension: 196,
          child: QrImageView(
            data: data,
            padding: const EdgeInsets.all(8),
            backgroundColor: Colors.white,
            semanticsLabel: 'QR พร้อมเพย์สำหรับชำระค่าปรับ',
          ),
        ),
      ),
      const SizedBox(height: 10),
      Text(
        'ให้ผู้เช่าสแกน QR ด้วยแอปธนาคาร',
        textAlign: TextAlign.center,
        style: _style(13, color: _muted),
      ),
    ],
  );
}

class _PromptPaySetupButton extends StatelessWidget {
  const _PromptPaySetupButton();

  @override
  Widget build(BuildContext context) => TextButton(
    onPressed: () => AppRoutes.openPromptPayAccount(context),
    style: TextButton.styleFrom(
      foregroundColor: AppColors.primaryColor,
      padding: EdgeInsets.zero,
      minimumSize: const Size(0, 32),
    ),
    child: Text(
      'ตั้งค่าพร้อมเพย์',
      style: _style(13, weight: FontWeight.w700, color: AppColors.primaryColor),
    ),
  );
}

class _Header extends StatelessWidget {
  const _Header({required this.isPayment, required this.itemName, this.title});

  final bool isPayment;
  final String itemName;
  final String? title;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Text(
          title ??
              (isPayment
                  ? 'ชำระค่าปรับผ่านพร้อมเพย์'
                  : 'บันทึกปัญหาการคืนสินค้า'),
          textAlign: TextAlign.center,
          style: _style(19, weight: FontWeight.w700),
        ),
        const SizedBox(height: 8),
        // ชื่อสินค้าเป็นป้ายเล็ก ๆ ให้รู้ว่ากำลังรายงานชิ้นไหน
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
          decoration: BoxDecoration(
            color: AppColors.primaryColor.withValues(alpha: 0.08),
            borderRadius: BorderRadius.circular(20),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.inventory_2_rounded,
                size: 14,
                color: AppColors.primaryColor,
              ),
              const SizedBox(width: 6),
              Flexible(
                child: Text(
                  itemName,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: _style(
                    12.5,
                    weight: FontWeight.w600,
                    color: AppColors.primaryColor,
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _SectionLabel extends StatelessWidget {
  const _SectionLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) =>
      Text(text, style: _style(14, weight: FontWeight.w700));
}

class _IssueChip extends StatelessWidget {
  const _IssueChip({
    required this.icon,
    required this.label,
    required this.fee,
    required this.selected,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final String fee;
  final bool selected;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final color = selected ? AppColors.primaryColor : _muted;
    return Semantics(
      checked: selected,
      button: true,
      child: Material(
        color: selected
            ? AppColors.primaryColor.withValues(alpha: 0.08)
            : Colors.white,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: BorderSide(
            color: selected ? AppColors.primaryColor : _line,
            width: selected ? 1.6 : 1,
          ),
        ),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(16),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 10, 10, 10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Icon(icon, size: 20, color: color),
                    const Spacer(),
                    Icon(
                      selected
                          ? Icons.check_circle_rounded
                          : Icons.radio_button_unchecked_rounded,
                      size: 18,
                      color: selected ? AppColors.primaryColor : _line,
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  label,
                  style: _style(13, weight: FontWeight.w700, color: _ink),
                ),
                Text('+$fee บาท', style: _style(11.5, color: _muted)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _TermsNote extends StatelessWidget {
  const _TermsNote({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(12),
    decoration: BoxDecoration(
      color: const Color(0xFFFFF7ED),
      borderRadius: BorderRadius.circular(14),
      border: Border.all(color: const Color(0xFFFED7AA)),
    ),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Icon(Icons.info_rounded, size: 18, color: _warn),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            text,
            style: _style(12.5, color: const Color(0xFF9A3412), height: 1.45),
          ),
        ),
      ],
    ),
  );
}

class _FeeCard extends StatelessWidget {
  const _FeeCard({required this.label, required this.amount});

  final String label;
  final String amount;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
    decoration: BoxDecoration(
      gradient: LinearGradient(
        colors: [
          AppColors.gradient1.withValues(alpha: 0.10),
          AppColors.gradient2.withValues(alpha: 0.16),
        ],
      ),
      borderRadius: BorderRadius.circular(18),
    ),
    child: Row(
      children: [
        const Icon(
          Icons.receipt_long_rounded,
          size: 20,
          color: AppColors.primaryColor,
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Text(label, style: _style(13, color: _muted)),
        ),
        Text.rich(
          TextSpan(
            children: [
              TextSpan(
                text: amount,
                style: _style(
                  22,
                  weight: FontWeight.w800,
                  color: AppColors.primaryColor,
                ),
              ),
              TextSpan(
                text: ' บาท',
                style: _style(
                  13,
                  weight: FontWeight.w600,
                  color: AppColors.primaryColor,
                ),
              ),
            ],
          ),
        ),
      ],
    ),
  );
}

class _ReportCard extends StatelessWidget {
  const _ReportCard({required this.report});

  final RentalReturnPenaltyReport report;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(16),
    decoration: BoxDecoration(
      color: const Color(0xFFF8FAFC),
      borderRadius: BorderRadius.circular(18),
      border: Border.all(color: _line),
    ),
    child: ReturnPenaltyReportSummary(report: report),
  );
}

class _ErrorNote extends StatelessWidget {
  const _ErrorNote({required this.message, this.action});

  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
    decoration: BoxDecoration(
      color: const Color(0xFFFEF2F2),
      borderRadius: BorderRadius.circular(14),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Icon(Icons.error_rounded, size: 18, color: _danger),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                message,
                style: _style(12.5, color: _danger, height: 1.4),
              ),
            ),
          ],
        ),
        if (action != null)
          Padding(padding: const EdgeInsets.only(left: 26), child: action)
        else
          const SizedBox(height: 4),
      ],
    ),
  );
}

class _Actions extends StatelessWidget {
  const _Actions({
    required this.busy,
    required this.primaryLabel,
    required this.primaryEnabled,
    required this.onPrimary,
    required this.closeLabel,
  });

  final bool busy;
  final String? primaryLabel;
  final bool primaryEnabled;
  final VoidCallback onPrimary;
  final String closeLabel;

  @override
  Widget build(BuildContext context) {
    final shape = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(16),
    );
    final close = OutlinedButton(
      onPressed: busy ? null : () => Navigator.of(context).pop(),
      style: OutlinedButton.styleFrom(
        foregroundColor: _muted,
        side: const BorderSide(color: _line),
        shape: shape,
      ),
      child: Text(closeLabel, style: _style(14, weight: FontWeight.w600)),
    );
    final label = primaryLabel;
    // ระหว่างรอผลยังแสดงปุ่มหลักพร้อมวงโหลด เพื่อไม่ให้ layout กระโดด
    final showPrimary = label != null || busy;
    return SizedBox(
      height: 50,
      child: Row(
        children: [
          Expanded(flex: showPrimary ? 2 : 1, child: close),
          if (showPrimary) ...[
            const SizedBox(width: 10),
            Expanded(
              flex: 3,
              child: ElevatedButton(
                onPressed: busy || !primaryEnabled ? null : onPrimary,
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.primaryColor,
                  foregroundColor: Colors.white,
                  disabledBackgroundColor: AppColors.primaryColor.withValues(
                    alpha: 0.35,
                  ),
                  disabledForegroundColor: Colors.white,
                  elevation: 0,
                  shape: shape,
                ),
                child: busy
                    ? const SizedBox.square(
                        dimension: 22,
                        child: CircularProgressIndicator(
                          strokeWidth: 2.5,
                          color: Colors.white,
                        ),
                      )
                    : Text(
                        label!,
                        style: _style(
                          14,
                          weight: FontWeight.w700,
                          color: Colors.white,
                        ),
                      ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class ReturnPenaltyReportSummary extends StatelessWidget {
  const ReturnPenaltyReportSummary({super.key, required this.report});

  final RentalReturnPenaltyReport report;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    spacing: 4,
    children: [
      Text(
        [
          if (report.damaged) 'สินค้าชำรุด',
          if (report.late) 'คืนเกินกำหนด',
        ].join(' และ '),
        style: Theme.of(context).textTheme.titleSmall,
      ),
      if (report.details.isNotEmpty) Text(report.details),
      Text('ค่าปรับ ${report.formattedAmount} บาท'),
    ],
  );
}
