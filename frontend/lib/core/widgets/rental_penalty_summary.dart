import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../models/rental_penalty_terms.dart';

class RentalPenaltySummary extends StatelessWidget {
  const RentalPenaltySummary({super.key, required this.terms});

  final RentalPenaltyTerms terms;

  @override
  Widget build(BuildContext context) {
    if (terms.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final text = theme.textTheme;
    final format = NumberFormat.decimalPattern('th');
    final damageTerms = terms.damageTerms.trim();
    final fees = [
      if (terms.damageFee > 0) (label: 'อุปกรณ์ชำรุด', amount: terms.damageFee),
      if (terms.lateReturnFee > 0)
        (label: 'คืนเกินกำหนด', amount: terms.lateReturnFee),
    ];
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border.all(color: colors.outlineVariant),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        spacing: 12,
        children: [
          Text(
            'ค่าปรับตามเงื่อนไขการเช่า',
            style: text.titleSmall?.copyWith(fontWeight: FontWeight.w700),
          ),
          for (final fee in fees)
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 12,
              children: [
                Expanded(child: Text(fee.label, style: text.bodyMedium)),
                Expanded(
                  child: Text(
                    '${format.format(fee.amount)} บาท / ครั้ง',
                    textAlign: TextAlign.end,
                    style: text.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
          if (damageTerms.isNotEmpty) ...[
            if (fees.isNotEmpty) const Divider(height: 1),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 4,
              children: [
                Text('เงื่อนไขกรณีชำรุด', style: text.labelLarge),
                Text(
                  damageTerms,
                  style: text.bodyMedium?.copyWith(
                    color: colors.onSurfaceVariant,
                    height: 1.5,
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}
