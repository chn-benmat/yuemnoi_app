import 'package:flutter/services.dart';

import 'baht_format.dart';

class BahtInputFormatter extends TextInputFormatter {
  const BahtInputFormatter({this.allowLeadingZero = true});

  final bool allowLeadingZero;

  static String digits(String value) => value.replaceAll(',', '');

  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    if (!newValue.composing.isCollapsed) return newValue;

    final plain = FilteringTextInputFormatter.digitsOnly.formatEditUpdate(
      oldValue,
      newValue,
    );
    if (!allowLeadingZero && plain.text.startsWith('0')) return oldValue;

    final grouped = groupBahtDigits(plain.text);
    final offset = newValue.selection.baseOffset;
    if (grouped == oldValue.text &&
        oldValue.selection.isCollapsed &&
        newValue.selection.isCollapsed &&
        offset >= 0 &&
        offset < grouped.length &&
        grouped.length == newValue.text.length + 1 &&
        grouped[offset] == ',' &&
        grouped.replaceRange(offset, offset + 1, '') == newValue.text) {
      // เลื่อนเคอร์เซอร์ข้ามจุลภาคเมื่อกดลบ เพื่อให้กดลบตัวเลขต่อได้
      return newValue.copyWith(
        text: grouped,
        selection: TextSelection.collapsed(
          offset: oldValue.selection.baseOffset == offset ? offset + 1 : offset,
        ),
      );
    }

    if (!plain.selection.isValid || grouped == plain.text) return plain;
    final firstGroupLength = (plain.text.length - 1) % 3 + 1;
    int groupedOffset(int digitOffset) =>
        digitOffset + (digitOffset + 2 - firstGroupLength) ~/ 3;

    return plain.copyWith(
      text: grouped,
      selection: plain.selection.copyWith(
        baseOffset: groupedOffset(plain.selection.baseOffset),
        extentOffset: groupedOffset(plain.selection.extentOffset),
      ),
    );
  }
}
