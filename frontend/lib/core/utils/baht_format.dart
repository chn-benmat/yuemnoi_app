import 'package:intl/intl.dart';

final _wholeBaht = NumberFormat('#,##0', 'th');
final _bahtWithSatang = NumberFormat('#,##0.00', 'th');
final _bahtAmount = NumberFormat('#,##0.##', 'th');

String formatBaht(num amount, {int? decimalDigits}) => switch (decimalDigits) {
  0 => _wholeBaht.format(amount),
  2 => _bahtWithSatang.format(amount),
  _ => _bahtAmount.format(amount),
};

String groupBahtDigits(String digits) {
  if (digits.length <= 3) return digits;
  final firstGroupLength = (digits.length - 1) % 3 + 1;
  final grouped = StringBuffer(digits.substring(0, firstGroupLength));
  for (var start = firstGroupLength; start < digits.length; start += 3) {
    grouped.write(',');
    grouped.write(digits.substring(start, start + 3));
  }
  return grouped.toString();
}

final _ungroupedBahtLabel = RegExp(
  r'^(\s*฿?\s*-?)([0-9]{4,})(?=(?:\.[0-9]+)?\s*(?:฿|บาท|/|$))',
);

String formatBahtLabel(String label) => label.replaceFirstMapped(
  _ungroupedBahtLabel,
  (match) => '${match[1]}${groupBahtDigits(match[2]!)}',
);
