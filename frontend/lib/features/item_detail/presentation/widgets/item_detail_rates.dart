import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../domain/entities/item_detail.dart';

class ItemDetailRates extends StatelessWidget {
  const ItemDetailRates({super.key, required this.item});

  final ItemDetail item;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final format = NumberFormat.decimalPattern('th');
    final rates = [
      if (item.hourlyPrice case final hourly?) (hourly, 'ชั่วโมง'),
      if (item.dailyPrice case final daily?) (daily, 'วัน'),
    ];

    return Wrap(
      spacing: 16,
      runSpacing: 8,
      children: [
        for (final (price, unit)
            in rates.isEmpty ? [(item.price, item.unitLabel)] : rates)
          Semantics(
            label: 'ค่าเช่า ${format.format(price)} บาทต่อ$unit',
            excludeSemantics: true,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'ต่อ$unit',
                  style: theme.textTheme.labelMedium?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: AlignmentDirectional.centerStart,
                  child: Text(
                    '฿${format.format(price)}',
                    style: theme.textTheme.titleLarge?.copyWith(
                      color: theme.colorScheme.onSurface,
                      fontWeight: FontWeight.w700,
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
