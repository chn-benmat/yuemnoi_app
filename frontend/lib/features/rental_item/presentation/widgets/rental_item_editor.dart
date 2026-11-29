import 'package:frontend/core/widgets/app_popup.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:frontend/core/widgets/app_dialog.dart';
import 'package:image_picker/image_picker.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/models/pickup_location.dart';
import '../../../../core/navigation/app_routes.dart';
import '../../../../core/services/app_permission_service.dart';
import '../../../../core/theme/app_form_field_styles.dart';
import '../../../../core/utils/app_image_compressor.dart';
import '../../../../core/utils/baht_input_formatter.dart';
import '../../../../core/utils/baht_format.dart';
import '../../../../core/widgets/app_primary_button.dart';
import '../../../../core/widgets/pickup_location_field.dart';
import '../../domain/entities/rental_item.dart';
import 'rental_category_dropdown_field.dart';
import 'rental_category_picker.dart';
import 'rental_item_form_value.dart';
import 'rental_item_photo_editor.dart';

class RentalItemEditor extends StatefulWidget {
  const RentalItemEditor({
    super.key,
    required this.onSubmit,
    this.onPreview,
    this.initialValue = const RentalItemFormValue(),
    this.isEditing = false,
    this.isSaving = false,
    this.didSave = false,
    this.errorMessage,
  });

  final RentalItemFormValue initialValue;
  final ValueChanged<RentalItemFormValue> onSubmit;
  final ValueChanged<RentalItemFormValue>? onPreview;
  final bool isEditing;
  final bool isSaving;
  final bool didSave;
  final String? errorMessage;

  @override
  State<RentalItemEditor> createState() => _RentalItemEditorState();
}

class _RentalItemEditorState extends State<RentalItemEditor> {
  final _formKey = GlobalKey<FormState>();
  final _imageKey = GlobalKey();
  final _pickupKey = GlobalKey();
  final _scrollController = ScrollController();
  final _fieldKeys = List.generate(
    8,
    (_) => GlobalKey<FormFieldState<String>>(),
  );
  final _nameFocus = FocusNode();
  final _descriptionFocus = FocusNode();
  late final TextEditingController _name;
  late final TextEditingController _description;
  late final TextEditingController _hourlyPrice;
  late final TextEditingController _dailyPrice;
  late final TextEditingController _damageFee;
  late final TextEditingController _lateReturnFee;
  late final TextEditingController _damageTerms;
  late final List<RentalItemPhoto> _photos;
  late String? _category;
  PickupLocation? _pickup;
  bool _showErrors = false;
  bool _picking = false;
  bool _showingConfirmation = false;
  bool _confirming = false;
  bool _allowExit = false;
  bool _askingToLeave = false;

  bool get _busy =>
      widget.isSaving || _picking || _confirming || _showingConfirmation;
  String get _prefix => widget.isEditing ? 'edit-item' : 'rental-item';

  bool get _dirty {
    final initial = widget.initialValue;
    return _name.text != initial.name ||
        _description.text != initial.description ||
        BahtInputFormatter.digits(_hourlyPrice.text) != initial.hourlyPrice ||
        BahtInputFormatter.digits(_dailyPrice.text) != initial.dailyPrice ||
        BahtInputFormatter.digits(_damageFee.text) != initial.damageFee ||
        BahtInputFormatter.digits(_lateReturnFee.text) !=
            initial.lateReturnFee ||
        _damageTerms.text != initial.damageTerms ||
        _category != initial.category ||
        _pickup != initial.pickupLocation ||
        !listEquals(_photos, initial.photos);
  }

  RentalItemFormValue get _value => RentalItemFormValue(
    name: _name.text.trim(),
    category: _category,
    description: _description.text.trim(),
    hourlyPrice: BahtInputFormatter.digits(_hourlyPrice.text.trim()),
    dailyPrice: BahtInputFormatter.digits(_dailyPrice.text.trim()),
    damageFee: BahtInputFormatter.digits(_damageFee.text.trim()),
    lateReturnFee: BahtInputFormatter.digits(_lateReturnFee.text.trim()),
    damageTerms: _damageTerms.text.trim(),
    photos: List.unmodifiable(_photos),
    pickupLocation: _pickup,
  );

  @override
  void initState() {
    super.initState();
    final initial = widget.initialValue;
    _name = TextEditingController(text: initial.name);
    _description = TextEditingController(text: initial.description);
    _hourlyPrice = TextEditingController(
      text: groupBahtDigits(initial.hourlyPrice),
    );
    _dailyPrice = TextEditingController(
      text: groupBahtDigits(initial.dailyPrice),
    );
    _damageFee = TextEditingController(
      text: groupBahtDigits(initial.damageFee),
    );
    _lateReturnFee = TextEditingController(
      text: groupBahtDigits(initial.lateReturnFee),
    );
    _damageTerms = TextEditingController(text: initial.damageTerms);
    _photos = [...initial.photos];
    _category = initial.category;
    _pickup = initial.pickupLocation;
  }

  @override
  void didUpdateWidget(covariant RentalItemEditor oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.isSaving && !widget.isSaving) _confirming = false;
  }

  @override
  void dispose() {
    _name.dispose();
    _description.dispose();
    _hourlyPrice.dispose();
    _dailyPrice.dispose();
    _damageFee.dispose();
    _lateReturnFee.dispose();
    _damageTerms.dispose();
    _scrollController.dispose();
    _nameFocus.dispose();
    _descriptionFocus.dispose();
    super.dispose();
  }

  Future<void> _requestBack() async {
    if (_busy || _askingToLeave) return;
    if (_dirty && !_allowExit) {
      _askingToLeave = true;
      final discard = await showAppDialog<bool>(
        context: context,
        builder: (context) => AppDialog(
          icon: Icons.edit_note_rounded,
          title: 'ออกโดยไม่บันทึก?',
          message: 'ข้อมูลที่กรอกและรูปภาพที่เปลี่ยนจะหายไป',
          // ปุ่มหลักคือ "กรอกต่อ" เพื่อกันการทิ้งข้อมูลโดยไม่ตั้งใจ
          actions: AppDialogActions(
            cancelLabel: 'ทิ้งการแก้ไข',
            onCancel: () => Navigator.of(context).pop(true),
            confirmLabel: 'กรอกต่อ',
            onConfirm: () => Navigator.of(context).pop(false),
          ),
        ),
      );
      _askingToLeave = false;
      if (discard != true || !mounted) return;
    }
    if (!mounted) return;
    setState(() => _allowExit = true);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) AppRoutes.pop(context);
    });
  }

  Future<void> _pickImages() async {
    if (_busy || _photos.length >= 5) return;
    setState(() => _picking = true);
    try {
      final permitted = await AppPermissionService.requestGalleryPermission(
        context,
      );
      if (!permitted || !mounted) return;
      final remaining = 5 - _photos.length;
      final selected = await ImagePicker().pickMultiImage(
        maxWidth: 1920,
        maxHeight: 1920,
        limit: remaining,
      );
      if (!mounted || selected.isEmpty) return;
      final additions = <RentalItemPhoto>[];
      for (final image in selected.take(remaining)) {
        final compressed = await AppImageCompressor.compress(
          bytes: await image.readAsBytes(),
          fileName: image.name,
        );
        additions.add(
          RentalItemPhoto.local(
            RentalItemImage(
              bytes: compressed.bytes,
              fileName: compressed.fileName,
            ),
          ),
        );
      }
      if (mounted) setState(() => _photos.addAll(additions));
    } catch (_) {
      if (mounted) {
        showAppPopup(
          context,
          content: Text('ไม่สามารถเตรียมรูปภาพได้ กรุณาลองใหม่'),
        );
      }
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  void _reorder(int oldIndex, int newIndex) {
    if (_busy) return;
    setState(() {
      final photo = _photos.removeAt(oldIndex);
      _photos.insert(newIndex, photo);
    });
  }

  Future<void> _chooseCategory(FormFieldState<String> field) async {
    FocusScope.of(context).unfocus();
    final selected = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (_) => RentalCategoryPicker(
        selected: _category,
        options: [
          if (_category != null &&
              !RentalCategoryDropdownField.options.contains(_category))
            _category!,
          ...RentalCategoryDropdownField.options,
        ],
      ),
    );
    if (selected == null || !mounted) return;
    setState(() => _category = selected);
    field.didChange(selected);
  }

  Future<void> _submit() async {
    if (_busy) return;
    FocusScope.of(context).unfocus();
    setState(() => _showErrors = true);
    final valid = _formKey.currentState!.validate();
    if (!valid || _photos.isEmpty || _photos.length > 5) {
      final firstError = _photos.isEmpty || _photos.length > 5
          ? _imageKey.currentContext
          : _fieldKeys
                    .where((key) => key.currentState?.hasError == true)
                    .firstOrNull
                    ?.currentContext ??
                _pickupKey.currentContext;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && firstError != null && firstError.mounted) {
          Scrollable.ensureVisible(
            firstError,
            duration: MediaQuery.disableAnimationsOf(context)
                ? Duration.zero
                : const Duration(milliseconds: 250),
            alignment: 0.15,
          );
        }
      });
      return;
    }
    final draft = _value;
    setState(() => _showingConfirmation = true);
    var answered = false;
    final confirmed = await showAppDialog<bool>(
      context: context,
      builder: (dialogContext) {
        void answer(bool value) {
          if (answered) return;
          answered = true;
          Navigator.of(dialogContext).pop(value);
        }

        return AppDialog(
          icon: widget.isEditing
              ? Icons.save_outlined
              : Icons.add_business_outlined,
          title: widget.isEditing
              ? 'ยืนยันการบันทึกการแก้ไข?'
              : 'ยืนยันการเพิ่มอุปกรณ์?',
          message: widget.isEditing
              ? 'ต้องการบันทึกการเปลี่ยนแปลงของ “${draft.name}” ใช่ไหม?'
              : 'ต้องการเพิ่ม “${draft.name}” เพื่อเปิดให้เช่าใช่ไหม?',
          actions: AppDialogActions(
            cancelKey: const Key('rental-confirm-cancel'),
            cancelLabel: 'ยกเลิก',
            onCancel: () => answer(false),
            confirmKey: const Key('rental-confirm-submit'),
            confirmLabel: 'ยืนยัน',
            onConfirm: () => answer(true),
          ),
        );
      },
    );
    if (!mounted) return;
    setState(() => _showingConfirmation = false);
    if (confirmed != true) return;
    if (_busy) return;
    setState(() => _confirming = true);
    widget.onSubmit(draft);
  }

  // แยกเครื่องหมายบังคับเป็น widget ต่างหาก เพื่อให้ข้อความ label ยังค้นหาได้ตรงตัว
  Widget _label(
    String label,
    Widget child, {
    bool required = false,
    bool optional = false,
  }) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 4,
        children: [
          Text(label, style: AppFormFieldStyles.labelTextStyle),
          if (required)
            Text(
              '*',
              semanticsLabel: 'จำเป็น',
              style: AppFormFieldStyles.labelTextStyle.copyWith(
                color: Theme.of(context).colorScheme.error,
              ),
            ),
          if (optional)
            const Text(
              '(ไม่บังคับ)',
              style: TextStyle(
                fontSize: 12,
                color: AppFormFieldStyles.outlinedHintColor,
              ),
            ),
        ],
      ),
      const SizedBox(height: 8),
      child,
    ],
  );

  InputDecoration _decoration(String hint, {String? helper}) =>
      AppFormFieldStyles.decoration(
        context,
        variant: AppFormFieldVariant.outlined,
      ).copyWith(
        hintText: hint,
        helperText: helper,
        helperMaxLines: 3,
        helperStyle: const TextStyle(
          fontSize: 12,
          color: AppFormFieldStyles.outlinedHintColor,
        ),
      );

  // ตรวจช่องที่ผูกกันซ้ำ เมื่อผู้ใช้แก้อีกช่องหลังกดส่งแล้ว ข้อความผิดพลาดจะได้หายทันที
  void _revalidate(int index) {
    if (_showErrors) _fieldKeys[index].currentState?.validate();
  }

  Widget _textField({
    required int index,
    required String id,
    required String label,
    required String hint,
    required TextEditingController controller,
    required FocusNode focus,
    String? helper,
    int? maxLength,
    int lines = 1,
  }) => KeyedSubtree(
    key: ValueKey('$_prefix-$id'),
    child: _label(
      label,
      required: true,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextFormField(
            key: _fieldKeys[index],
            controller: controller,
            focusNode: focus,
            style: AppFormFieldStyles.textStyle,
            maxLength: maxLength,
            // ช่องหลายบรรทัดขยายตามเนื้อหา ผู้ใช้จะได้เห็นสิ่งที่พิมพ์ทั้งหมด
            maxLines: lines == 1 ? 1 : lines * 2,
            minLines: lines,
            textInputAction: lines == 1
                ? TextInputAction.next
                : TextInputAction.newline,
            keyboardType: lines == 1
                ? TextInputType.text
                : TextInputType.multiline,
            textCapitalization: TextCapitalization.sentences,
            onChanged: (_) => setState(() {}),
            decoration: _decoration(
              hint,
              helper: helper,
            ).copyWith(hintMaxLines: lines),
            validator: (value) {
              if (value == null || value.trim().isEmpty)
                return 'กรุณาระบุ$label';
              if (maxLength != null && value.runes.length > maxLength)
                return '$labelยาวเกิน $maxLength ตัวอักษร';
              return null;
            },
          ),
        ],
      ),
    ),
  );

  Widget _priceField({
    required int index,
    required String id,
    required String label,
    required TextEditingController controller,
    TextEditingController? fallbackPrice,
    required TextInputAction action,
    required String hint,
    String? helper,
    VoidCallback? onChanged,
  }) => KeyedSubtree(
    key: ValueKey('$_prefix-$id'),
    child: _label(
      label,
      TextFormField(
        key: _fieldKeys[index],
        controller: controller,
        style: AppFormFieldStyles.textStyle,
        keyboardType: TextInputType.number,
        textInputAction: action,
        inputFormatters: const [BahtInputFormatter(allowLeadingZero: false)],
        onChanged: (_) {
          setState(() {});
          onChanged?.call();
        },
        decoration: _decoration(hint, helper: helper).copyWith(
          prefixIconConstraints: const BoxConstraints.tightFor(width: 26),
          prefixIcon: const Center(child: Text('฿')),
          suffixIcon: Padding(
            padding: const EdgeInsetsDirectional.only(end: 7),
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                'บาท',
                style: const TextStyle(
                  fontSize: 12,
                  color: AppFormFieldStyles.outlinedHintColor,
                ),
              ),
            ),
          ),
        ),
        validator: (value) {
          final text = value?.trim() ?? '';
          if (text.isEmpty) {
            return fallbackPrice?.text.trim().isEmpty == true
                ? 'ระบุราคาอย่างน้อย 1 แบบ'
                : null;
          }
          final price = int.tryParse(BahtInputFormatter.digits(text));
          return price == null || price <= 0 || price > 2147483647
              ? 'ยอดเงินไม่ถูกต้อง'
              : null;
        },
      ),
    ),
  );

  Widget _section(String title, {String? subtitle}) => Padding(
    padding: const EdgeInsets.only(bottom: 10),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
        ),
        if (subtitle != null) ...[
          const SizedBox(height: 4),
          Text(
            subtitle,
            style: const TextStyle(
              color: AppFormFieldStyles.outlinedHintColor,
              fontSize: 13,
            ),
          ),
        ],
      ],
    ),
  );

  Widget get _separator =>
      const Padding(padding: EdgeInsets.symmetric(vertical: 8));

  Widget _form() => Form(
    key: _formKey,
    autovalidateMode: _showErrors
        ? AutovalidateMode.onUserInteraction
        : AutovalidateMode.disabled,
    child: ListView(
      controller: _scrollController,
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      padding: const EdgeInsets.fromLTRB(24, 20, 24, 32),
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            KeyedSubtree(
              key: _imageKey,
              child: RentalItemPhotoEditor(
                key: ValueKey(
                  widget.isEditing ? 'edit-item-images' : 'add-rental-images',
                ),
                photos: _photos,
                isPicking: _picking,
                errorText: !_showErrors
                    ? null
                    : _photos.isEmpty
                    ? 'กรุณาเพิ่มรูปภาพอย่างน้อย 1 รูป'
                    : _photos.length > 5
                    ? 'เพิ่มรูปภาพได้ไม่เกิน 5 รูป'
                    : null,
                onAdd: _pickImages,
                onRemove: (index) => setState(() => _photos.removeAt(index)),
                onReorder: _reorder,
              ),
            ),
            _separator,
            _section('ข้อมูลอุปกรณ์'),
            _textField(
              index: 0,
              id: 'name',
              label: 'ชื่ออุปกรณ์',
              hint: 'เช่น กล้อง Canon EOS R50 พร้อมเลนส์ 18-45mm',
              helper: 'ใส่ยี่ห้อและรุ่น ผู้เช่าจะค้นหาเจอง่ายขึ้น',
              controller: _name,
              focus: _nameFocus,
              maxLength: 150,
            ),
            const SizedBox(height: 10),
            _label(
              'หมวดหมู่',
              required: true,
              FormField<String>(
                key: _fieldKeys[1],
                initialValue: _category,
                validator: (value) =>
                    value == null ? 'กรุณาเลือกหมวดหมู่' : null,
                builder: (field) => InkWell(
                  key: ValueKey('$_prefix-category'),
                  borderRadius: BorderRadius.circular(16),
                  onTap: () => _chooseCategory(field),
                  child: InputDecorator(
                    decoration: _decoration('เลือกหมวดหมู่').copyWith(
                      errorText: field.errorText,
                      suffixIcon: const Icon(Icons.keyboard_arrow_down_rounded),
                    ),
                    child: Text(
                      _category ?? 'เลือกหมวดหมู่',
                      style: AppFormFieldStyles.textStyle.copyWith(
                        color: _category == null
                            ? AppFormFieldStyles.outlinedHintColor
                            : null,
                      ),
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 20),
            _textField(
              index: 2,
              id: 'description',
              label: 'คำอธิบาย',
              hint:
                  'สภาพอุปกรณ์: ใช้งานได้ปกติ มีรอยขีดข่วนเล็กน้อย\n'
                  'ของที่ให้ไปด้วย: แบตเตอรี่ 2 ก้อน ที่ชาร์จ กระเป๋า\n'
                  'ข้อควรระวัง: ห้ามใช้งานขณะฝนตก',
              helper: 'ยิ่งละเอียด ผู้เช่ายิ่งตัดสินใจได้ง่าย',
              controller: _description,
              focus: _descriptionFocus,
              maxLength: 2000,
              lines: 4,
            ),
            _separator,
            _section(
              'ราคาเช่า',
              subtitle:
                  'ระบุอย่างน้อย 1 แบบ ผู้เช่าจะเลือกเช่าได้ตามแบบที่คุณเปิดไว้',
            ),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 12,
              children: [
                Expanded(
                  child: _priceField(
                    index: 3,
                    id: 'hourly-price',
                    label: 'ราคาต่อชั่วโมง',
                    controller: _hourlyPrice,
                    fallbackPrice: _dailyPrice,
                    action: TextInputAction.next,
                    hint: 'เช่น 50',
                  ),
                ),
                Expanded(
                  child: _priceField(
                    index: 4,
                    id: 'daily-price',
                    label: 'ราคาต่อวัน',
                    controller: _dailyPrice,
                    action: TextInputAction.next,
                    hint: 'เช่น 300',
                    // ราคาต่อชั่วโมงบังคับเฉพาะเมื่อไม่มีราคาต่อวัน จึงต้องตรวจใหม่
                    onChanged: () => _revalidate(3),
                  ),
                ),
              ],
            ),
            _separator,
            _section('ค่าปรับ', subtitle: 'เว้นว่างได้หากไม่มีค่าปรับ'),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: 12,
              children: [
                Expanded(
                  child: _priceField(
                    index: 5,
                    id: 'damage-fee',
                    label: 'ค่าปรับกรณีชำรุด',
                    controller: _damageFee,
                    action: TextInputAction.next,
                    hint: 'เช่น 500',
                    helper: 'ต่อครั้งที่ชำรุด',
                    // เงื่อนไขกรณีชำรุดบังคับเมื่อมีค่าปรับนี้ จึงต้องตรวจใหม่
                    onChanged: () => _revalidate(7),
                  ),
                ),
                Expanded(
                  child: _priceField(
                    index: 6,
                    id: 'late-return-fee',
                    label: 'ค่าปรับคืนเกินกำหนด',
                    controller: _lateReturnFee,
                    action: TextInputAction.next,
                    hint: 'เช่น 100',
                    helper: 'ต่อครั้งที่คืนช้า',
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            _label(
              'เงื่อนไขกรณีชำรุด',
              required: _damageFee.text.trim().isNotEmpty,
              optional: _damageFee.text.trim().isEmpty,
              TextFormField(
                key: _fieldKeys[7],
                controller: _damageTerms,
                maxLength: 500,
                minLines: 2,
                maxLines: 6,
                keyboardType: TextInputType.multiline,
                textCapitalization: TextCapitalization.sentences,
                onChanged: (_) => setState(() {}),
                style: AppFormFieldStyles.textStyle,
                decoration: _decoration(
                  'เช่น อุปกรณ์ตกแตกหรือมีชิ้นส่วนเสียหาย',
                  helper: _damageFee.text.trim().isEmpty
                      ? 'ต้องกรอกเมื่อกำหนดค่าปรับกรณีชำรุด'
                      : 'บอกว่าความเสียหายแบบไหนที่จะคิดค่าปรับ',
                ),
                validator: (value) =>
                    _damageFee.text.isNotEmpty && (value ?? '').trim().isEmpty
                    ? 'กรุณาระบุเงื่อนไขกรณีชำรุด'
                    : null,
              ),
            ),
            _separator,
            KeyedSubtree(
              key: _pickupKey,
              child: PickupLocationField(
                variant: AppFormFieldVariant.outlined,
                value: _pickup,
                enabled: !_busy,
                onChanged: (value) => setState(() => _pickup = value),
              ),
            ),
          ],
        ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) {
    final saved = widget.didSave;
    return PopScope<Object?>(
      canPop: saved || _allowExit || (!_dirty && !_busy),
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _requestBack();
      },
      child: Scaffold(
        backgroundColor: Colors.white,
        appBar: AppBar(
          elevation: 0,
          scrolledUnderElevation: 0,
          centerTitle: true,
          toolbarHeight: 64,
          bottom: const PreferredSize(
            preferredSize: Size.fromHeight(1),
            child: Divider(
              height: 1,
              color: AppFormFieldStyles.outlinedDisabledColor,
            ),
          ),
          leading: IconButton(
            tooltip: 'ย้อนกลับ',
            onPressed: _busy ? null : _requestBack,
            icon: const Icon(Icons.arrow_back_rounded),
          ),
          title: Text(
            widget.isEditing ? 'แก้ไขอุปกรณ์' : 'เพิ่มอุปกรณ์ให้เช่า',
            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
          ),
        ),
        body: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 680),
            child: Column(
              children: [
                Expanded(
                  child: AbsorbPointer(absorbing: _busy, child: _form()),
                ),
                DecoratedBox(
                  decoration: const BoxDecoration(
                    color: Colors.white,
                    border: Border(
                      top: BorderSide(
                        color: AppFormFieldStyles.outlinedDisabledColor,
                      ),
                    ),
                  ),
                  child: SafeArea(
                    top: false,
                    minimum: const EdgeInsets.fromLTRB(24, 12, 24, 16),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (widget.errorMessage != null && !_busy)
                          Padding(
                            padding: const EdgeInsets.only(bottom: 10),
                            child: Text(
                              widget.errorMessage!,
                              style: TextStyle(
                                fontSize: 13,
                                color: Theme.of(context).colorScheme.error,
                              ),
                            ),
                          ),
                        Row(
                          children: [
                            if (widget.onPreview != null) ...[
                              Expanded(
                                child: SizedBox(
                                  height: 56,
                                  child: OutlinedButton(
                                    key: ValueKey(
                                      widget.isEditing
                                          ? 'edit-item-preview'
                                          : 'add-rental-preview',
                                    ),
                                    onPressed: _busy
                                        ? null
                                        : () {
                                            FocusScope.of(context).unfocus();
                                            widget.onPreview!(_value);
                                          },
                                    style: OutlinedButton.styleFrom(
                                      foregroundColor: AppColors.primaryColor,
                                      side: const BorderSide(
                                        color: AppColors.primaryColor,
                                      ),
                                      shape: RoundedRectangleBorder(
                                        borderRadius: BorderRadius.circular(16),
                                      ),
                                    ),
                                    child: const Text('ตัวอย่าง'),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 12),
                            ],
                            Expanded(
                              flex: 2,
                              child: AppPrimaryButton(
                                key: ValueKey(
                                  widget.isEditing
                                      ? 'edit-item-submit'
                                      : 'add-rental-submit',
                                ),
                                text: widget.isEditing
                                    ? 'บันทึกการแก้ไข'
                                    : 'เพิ่มอุปกรณ์',
                                borderRadius: 16,
                                isLoading: widget.isSaving || _confirming,
                                onPressed: _busy ? null : _submit,
                              ),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
