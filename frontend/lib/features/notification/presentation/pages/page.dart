import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';

import '../../../../core/constants/colors.dart';
import '../../../../core/navigation/app_routes.dart';
import '../../../../core/navigation/notification_navigation.dart';
import '../../../../core/network/auth_session.dart';
import '../../../../core/network/supabase_client.dart';
import '../../../../core/services/fcm_service.dart';
import '../../../../core/theme/app_text_styles.dart';
import '../../domain/app_notification.dart';
import '../bloc/notification_cubit.dart';

class NotificationPage extends StatefulWidget {
  const NotificationPage({super.key});

  @override
  State<NotificationPage> createState() => _NotificationPageState();
}

class _NotificationPageState extends State<NotificationPage>
    with WidgetsBindingObserver {
  final _inbox = NotificationCubit();
  StreamSubscription<void>? _pushUpdates;
  StreamSubscription<Object?>? _authChanges;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _pushUpdates = FcmService.instance.updates.listen(
      (_) => unawaited(_inbox.load()),
    );
    if (SupabaseConfig.isInitialized) {
      _authChanges = SupabaseConfig.client.auth.onAuthStateChange.listen((_) {
        if (mounted && AuthSession.userId != _inbox.state.userId)
          unawaited(_inbox.load());
      }, onError: (Object _) {});
    }
    unawaited(_inbox.load());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(_inbox.load());
  }

  Future<void> _open(AppNotification item) async {
    final userId = AuthSession.userId;
    if (userId == null || userId != _inbox.state.userId) return;
    final router = GoRouter.of(context);
    await _inbox.markRead(item);
    if (!mounted || AuthSession.userId != userId) return;
    await openAppNotification(router, item);
    if (mounted) await _inbox.load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_pushUpdates?.cancel());
    unawaited(_authChanges?.cancel());
    unawaited(_inbox.close());
    super.dispose();
  }

  bool _unreadOnly = false;

  @override
  Widget build(BuildContext context) => Scaffold(
    backgroundColor: _NotifPalette.bg,
    body: BlocBuilder<NotificationCubit, NotificationInboxState>(
      bloc: _inbox,
      builder: (context, state) {
        final signedIn =
            AuthSession.userId != null && AuthSession.userId == state.userId;
        final unread = signedIn
            ? state.items.where((item) => !item.isRead).length
            : 0;
        return Column(
          children: [
            _Header(
              unread: unread,
              showFilters: signedIn && state.items.isNotEmpty,
              unreadOnly: _unreadOnly,
              onFilter: (value) => setState(() => _unreadOnly = value),
            ),
            Expanded(child: _buildInbox(context, state)),
          ],
        );
      },
    ),
  );

  Widget _buildInbox(BuildContext context, NotificationInboxState state) {
    if (AuthSession.userId == null || AuthSession.userId != state.userId) {
      return _StatusView(
        icon: Icons.notifications_active_rounded,
        title: 'อย่าพลาดทุกความเคลื่อนไหว',
        message: 'แชทใหม่ คำขอยืม และเวลาคืนของ จะเด้งมาที่นี่',
        action: 'เข้าสู่ระบบเพื่อดูการแจ้งเตือน',
        onAction: () async {
          await AppRoutes.pushLogin(context);
          if (mounted) await _inbox.load();
        },
      );
    }
    if (state.items.isEmpty && state.loading) return const _SkeletonList();
    if (state.items.isEmpty && state.failed) {
      return _StatusView(
        icon: Icons.wifi_off_rounded,
        title: 'อุ๊ย โหลดไม่ขึ้น',
        message: 'เช็กอินเทอร์เน็ตแล้วลองใหม่อีกครั้งนะ',
        action: 'โหลดแจ้งเตือนไม่สำเร็จ ลองอีกครั้ง',
        onAction: _inbox.load,
      );
    }

    final items = _unreadOnly
        ? state.items.where((item) => !item.isRead).toList()
        : state.items;
    final children = <Widget>[];
    String? lastGroup;
    var index = 0;
    for (final item in items) {
      final group = _groupLabel(item.updatedAt);
      if (group != lastGroup) {
        children.add(_SectionLabel(group));
        lastGroup = group;
      }
      children.add(
        _NotificationCard(
          key: ValueKey(item.id),
          item: item,
          index: index++,
          onTap: () => unawaited(_open(item)),
        ),
      );
    }

    return RefreshIndicator(
      color: AppColors.primaryColor,
      onRefresh: _inbox.load,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 120),
        children: [
          if (items.isEmpty)
            _unreadOnly
                ? const _EmptyView(
                    icon: Icons.done_all_rounded,
                    title: 'อ่านครบหมดแล้ว เก่งมาก!',
                    message: 'ไม่มีแจ้งเตือนค้างอ่านเลย',
                  )
                : const _EmptyView(
                    icon: Icons.notifications_none_rounded,
                    title: 'ยังไม่มีการแจ้งเตือน',
                    message: 'ลองยืมของหรือปล่อยเช่าดู แล้วอัปเดตจะมาที่นี่',
                  ),
          ...children,
          if (state.loading)
            const Padding(
              padding: EdgeInsets.all(16),
              child: Center(
                child: SizedBox(
                  width: 22,
                  height: 22,
                  child: CircularProgressIndicator(
                    strokeWidth: 2.4,
                    color: AppColors.primaryColor,
                  ),
                ),
              ),
            )
          else if (state.hasMore)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Center(
                child: TextButton.icon(
                  style: TextButton.styleFrom(
                    foregroundColor: AppColors.primaryColor,
                    textStyle: const TextStyle(
                      fontFamily: AppTextStyles.fontFamily,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  onPressed: () => unawaited(_inbox.load(more: true)),
                  icon: Icon(
                    state.failed
                        ? Icons.refresh_rounded
                        : Icons.expand_more_rounded,
                  ),
                  label: Text(state.failed ? 'ลองอีกครั้ง' : 'ดูเพิ่มเติม'),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

// จัดกลุ่มตามวันปฏิทินของเครื่อง เพื่อให้หัวข้อ "วันนี้/เมื่อวาน" ตรงกับที่ผู้ใช้เห็น
String _groupLabel(DateTime? time) {
  if (time == null) return 'ก่อนหน้านี้';
  final now = DateTime.now();
  final local = time.toLocal();
  final days = DateTime(
    now.year,
    now.month,
    now.day,
  ).difference(DateTime(local.year, local.month, local.day)).inDays;
  if (days <= 0) return 'วันนี้';
  if (days == 1) return 'เมื่อวาน';
  if (days < 7) return 'สัปดาห์นี้';
  return 'ก่อนหน้านี้';
}

String _relativeTime(DateTime? time) {
  if (time == null) return '';
  final local = time.toLocal();
  final diff = DateTime.now().difference(local);
  if (diff.inMinutes < 1) return 'เมื่อกี้';
  if (diff.inMinutes < 60) return '${diff.inMinutes} นาที';
  if (diff.inHours < 24) return '${diff.inHours} ชม.';
  if (diff.inDays < 7) return '${diff.inDays} วัน';
  return DateFormat('d/M HH:mm').format(local);
}

class _NotifPalette {
  static const bg = Color(0xFFF6F4FB);
  static const ink = Color(0xFF16112A);
  static const muted = Color(0xFF6E6A80);
}

class _TypeStyle {
  const _TypeStyle(this.icon, this.from, this.to, this.tag);
  final IconData icon;
  final Color from;
  final Color to;
  final String tag;

  static _TypeStyle of(String type) => switch (type) {
    'chat_message' => const _TypeStyle(
      Icons.chat_bubble_rounded,
      Color(0xFF3B82F6),
      Color(0xFF22D3EE),
      'แชท',
    ),
    'rental_request_received' => const _TypeStyle(
      Icons.handshake_rounded,
      Color(0xFF7400C9),
      Color(0xFFC185FF),
      'คำขอยืม',
    ),
    'identity_approved' => const _TypeStyle(
      Icons.verified_rounded,
      Color(0xFF10B981),
      Color(0xFF84CC16),
      'ยืนยันตัวตน',
    ),
    'rental_review_pending' => const _TypeStyle(
      Icons.star_rounded,
      Color(0xFFF59E0B),
      Color(0xFFFBBF24),
      'รีวิว',
    ),
    'rental_due_1h' || 'rental_due_30m' => const _TypeStyle(
      Icons.alarm_rounded,
      Color(0xFFF43F5E),
      Color(0xFFFB923C),
      'ใกล้ถึงเวลาคืน',
    ),
    'rental_queue_ready' => const _TypeStyle(
      Icons.schedule_rounded,
      Color(0xFFEC4899),
      Color(0xFFF472B6),
      'ถึงคิวแล้ว',
    ),
    _ => const _TypeStyle(
      Icons.inventory_2_rounded,
      Color(0xFF8B5CF6),
      Color(0xFFA78BFA),
      'อัปเดต',
    ),
  };
}

class _Header extends StatelessWidget {
  const _Header({
    required this.unread,
    required this.showFilters,
    required this.unreadOnly,
    required this.onFilter,
  });

  final int unread;
  final bool showFilters;
  final bool unreadOnly;
  final ValueChanged<bool> onFilter;

  @override
  Widget build(BuildContext context) => Container(
    decoration: const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [
          AppColors.primaryColor,
          AppColors.gradient1,
          Color(0xFFA855F7),
        ],
      ),
      borderRadius: BorderRadius.vertical(bottom: Radius.circular(28)),
      boxShadow: [
        BoxShadow(
          color: Color(0x337400C9),
          blurRadius: 24,
          offset: Offset(0, 8),
        ),
      ],
    ),
    child: SafeArea(
      bottom: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 14, 20, 18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Expanded(
                  child: Text(
                    'การแจ้งเตือน',
                    style: TextStyle(
                      fontFamily: AppTextStyles.fontFamily,
                      fontSize: 24,
                      fontWeight: FontWeight.w800,
                      color: Colors.white,
                      letterSpacing: -0.4,
                    ),
                  ),
                ),
                AnimatedSwitcher(
                  duration: const Duration(milliseconds: 250),
                  transitionBuilder: (child, animation) =>
                      ScaleTransition(scale: animation, child: child),
                  child: unread == 0
                      ? const SizedBox.shrink()
                      : Container(
                          key: ValueKey(unread),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 6,
                          ),
                          decoration: BoxDecoration(
                            color: Colors.white,
                            borderRadius: BorderRadius.circular(99),
                          ),
                          child: Text(
                            'ใหม่ ${unread > 99 ? '99+' : unread}',
                            style: const TextStyle(
                              fontFamily: AppTextStyles.fontFamily,
                              fontSize: 13,
                              fontWeight: FontWeight.w800,
                              color: AppColors.primaryColor,
                            ),
                          ),
                        ),
                ),
              ],
            ),
            const SizedBox(height: 2),
            Text(
              unread == 0
                  ? 'อัปเดตครบทุกเรื่องแล้ว'
                  : 'มี $unread เรื่องที่ยังไม่ได้อ่าน',
              style: TextStyle(
                fontFamily: AppTextStyles.fontFamily,
                fontSize: 13,
                color: Colors.white.withValues(alpha: 0.82),
              ),
            ),
            if (showFilters) ...[
              const SizedBox(height: 14),
              Row(
                children: [
                  _FilterChip(
                    label: 'ทั้งหมด',
                    selected: !unreadOnly,
                    onTap: () => onFilter(false),
                  ),
                  const SizedBox(width: 8),
                  _FilterChip(
                    label: 'ยังไม่อ่าน',
                    selected: unreadOnly,
                    onTap: () => onFilter(true),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    ),
  );
}

class _FilterChip extends StatelessWidget {
  const _FilterChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: GestureDetector(
      onTap: onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOutCubic,
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
        decoration: BoxDecoration(
          color: selected ? Colors.white : Colors.white.withValues(alpha: 0.16),
          borderRadius: BorderRadius.circular(99),
          border: Border.all(
            color: Colors.white.withValues(alpha: selected ? 1 : 0.3),
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontFamily: AppTextStyles.fontFamily,
            fontSize: 13,
            fontWeight: FontWeight.w700,
            color: selected ? AppColors.primaryColor : Colors.white,
          ),
        ),
      ),
    ),
  );
}

class _SectionLabel extends StatelessWidget {
  const _SectionLabel(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(4, 16, 4, 8),
    child: Text(
      text,
      style: const TextStyle(
        fontFamily: AppTextStyles.fontFamily,
        fontSize: 13,
        fontWeight: FontWeight.w800,
        color: _NotifPalette.muted,
        letterSpacing: 0.2,
      ),
    ),
  );
}

class _NotificationCard extends StatefulWidget {
  const _NotificationCard({
    super.key,
    required this.item,
    required this.index,
    required this.onTap,
  });

  final AppNotification item;
  final int index;
  final VoidCallback onTap;

  @override
  State<_NotificationCard> createState() => _NotificationCardState();
}

class _NotificationCardState extends State<_NotificationCard> {
  bool _pressed = false;

  @override
  Widget build(BuildContext context) {
    final item = widget.item;
    final style = _TypeStyle.of(item.type);
    final unread = !item.isRead;
    // ไล่จังหวะการ์ดให้ค่อยๆ โผล่ แต่จำกัดเพดานไว้ไม่ให้รายการท้ายๆ รอนาน
    final duration = 260 + 45 * (widget.index > 8 ? 8 : widget.index);

    return TweenAnimationBuilder<double>(
      tween: Tween(begin: 0, end: 1),
      duration: Duration(milliseconds: duration),
      curve: Curves.easeOutCubic,
      builder: (context, t, child) => Opacity(
        opacity: t,
        child: Transform.translate(
          offset: Offset(0, 16 * (1 - t)),
          child: child,
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: AnimatedScale(
          scale: _pressed ? 0.97 : 1,
          duration: const Duration(milliseconds: 120),
          child: Material(
            color: Colors.white,
            borderRadius: BorderRadius.circular(20),
            child: InkWell(
              borderRadius: BorderRadius.circular(20),
              onTap: widget.onTap,
              onHighlightChanged: (value) => setState(() => _pressed = value),
              child: Ink(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(
                    color: unread
                        ? style.from.withValues(alpha: 0.28)
                        : const Color(0xFFEDEAF5),
                  ),
                  boxShadow: [
                    BoxShadow(
                      color: unread
                          ? style.from.withValues(alpha: 0.12)
                          : const Color(0x0A16112A),
                      blurRadius: unread ? 18 : 10,
                      offset: const Offset(0, 6),
                    ),
                  ],
                ),
                padding: const EdgeInsets.all(14),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Container(
                      width: 46,
                      height: 46,
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: [style.from, style.to],
                        ),
                        borderRadius: BorderRadius.circular(15),
                        boxShadow: [
                          BoxShadow(
                            color: style.from.withValues(alpha: 0.3),
                            blurRadius: 10,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Icon(style.icon, color: Colors.white, size: 24),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Flexible(
                                child: Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 8,
                                    vertical: 2,
                                  ),
                                  decoration: BoxDecoration(
                                    color: style.from.withValues(alpha: 0.1),
                                    borderRadius: BorderRadius.circular(99),
                                  ),
                                  child: Text(
                                    style.tag,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontFamily: AppTextStyles.fontFamily,
                                      fontSize: 11,
                                      fontWeight: FontWeight.w800,
                                      color: style.from,
                                    ),
                                  ),
                                ),
                              ),
                              const Spacer(),
                              Text(
                                _relativeTime(item.updatedAt),
                                style: TextStyle(
                                  fontFamily: AppTextStyles.fontFamily,
                                  fontSize: 12,
                                  fontWeight: unread
                                      ? FontWeight.w700
                                      : FontWeight.w500,
                                  color: unread
                                      ? AppColors.primaryColor
                                      : _NotifPalette.muted,
                                ),
                              ),
                              if (unread) ...[
                                const SizedBox(width: 6),
                                Container(
                                  width: 8,
                                  height: 8,
                                  decoration: const BoxDecoration(
                                    color: Color(0xFFF43F5E),
                                    shape: BoxShape.circle,
                                  ),
                                ),
                              ],
                            ],
                          ),
                          const SizedBox(height: 6),
                          Text(
                            item.title,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontFamily: AppTextStyles.fontFamily,
                              fontSize: 15,
                              height: 1.3,
                              fontWeight: unread
                                  ? FontWeight.w800
                                  : FontWeight.w600,
                              color: _NotifPalette.ink,
                            ),
                          ),
                          if (item.body.isNotEmpty) ...[
                            const SizedBox(height: 3),
                            Text(
                              item.body,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontFamily: AppTextStyles.fontFamily,
                                fontSize: 13,
                                height: 1.4,
                                color: _NotifPalette.muted,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _GlowIcon extends StatelessWidget {
  const _GlowIcon(this.icon);
  final IconData icon;

  @override
  Widget build(BuildContext context) => Container(
    width: 96,
    height: 96,
    decoration: BoxDecoration(
      shape: BoxShape.circle,
      gradient: const LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [AppColors.gradient1, AppColors.gradient2],
      ),
      boxShadow: [
        BoxShadow(
          color: AppColors.primaryColor.withValues(alpha: 0.3),
          blurRadius: 30,
          offset: const Offset(0, 12),
        ),
      ],
    ),
    child: Icon(icon, color: Colors.white, size: 44),
  );
}

class _EmptyView extends StatelessWidget {
  const _EmptyView({
    required this.icon,
    required this.title,
    required this.message,
  });

  final IconData icon;
  final String title;
  final String message;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 72),
    child: Column(
      children: [
        _GlowIcon(icon),
        const SizedBox(height: 20),
        Text(
          title,
          textAlign: TextAlign.center,
          style: const TextStyle(
            fontFamily: AppTextStyles.fontFamily,
            fontSize: 18,
            fontWeight: FontWeight.w800,
            color: _NotifPalette.ink,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          message,
          textAlign: TextAlign.center,
          style: const TextStyle(
            fontFamily: AppTextStyles.fontFamily,
            fontSize: 14,
            color: _NotifPalette.muted,
          ),
        ),
      ],
    ),
  );
}

class _StatusView extends StatelessWidget {
  const _StatusView({
    required this.icon,
    required this.title,
    required this.message,
    required this.action,
    required this.onAction,
  });

  final IconData icon;
  final String title;
  final String message;
  final String action;
  final Future<void> Function() onAction;

  @override
  Widget build(BuildContext context) => Center(
    child: SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(32, 24, 32, 120),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          _GlowIcon(icon),
          const SizedBox(height: 20),
          Text(
            title,
            textAlign: TextAlign.center,
            style: const TextStyle(
              fontFamily: AppTextStyles.fontFamily,
              fontSize: 19,
              fontWeight: FontWeight.w800,
              color: _NotifPalette.ink,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            message,
            textAlign: TextAlign.center,
            style: const TextStyle(
              fontFamily: AppTextStyles.fontFamily,
              fontSize: 14,
              height: 1.4,
              color: _NotifPalette.muted,
            ),
          ),
          const SizedBox(height: 22),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.primaryColor,
              foregroundColor: Colors.white,
              padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
              shape: const StadiumBorder(),
              textStyle: const TextStyle(
                fontFamily: AppTextStyles.fontFamily,
                fontSize: 15,
                fontWeight: FontWeight.w800,
              ),
            ),
            onPressed: () => unawaited(onAction()),
            child: Text(action),
          ),
        ],
      ),
    ),
  );
}

class _SkeletonList extends StatefulWidget {
  const _SkeletonList();

  @override
  State<_SkeletonList> createState() => _SkeletonListState();
}

class _SkeletonListState extends State<_SkeletonList>
    with SingleTickerProviderStateMixin {
  late final _pulse = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 900),
  )..repeat(reverse: true);

  @override
  void dispose() {
    _pulse.dispose();
    super.dispose();
  }

  Widget _bar(double width, double height) => Container(
    width: width,
    height: height,
    decoration: BoxDecoration(
      color: const Color(0xFFE9E4F5),
      borderRadius: BorderRadius.circular(8),
    ),
  );

  @override
  Widget build(BuildContext context) => FadeTransition(
    opacity: Tween<double>(begin: 0.45, end: 1).animate(_pulse),
    child: ListView.builder(
      padding: const EdgeInsets.fromLTRB(16, 24, 16, 120),
      physics: const NeverScrollableScrollPhysics(),
      itemCount: 5,
      itemBuilder: (context, _) => Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Row(
          children: [
            Container(
              width: 46,
              height: 46,
              decoration: BoxDecoration(
                color: const Color(0xFFE9E4F5),
                borderRadius: BorderRadius.circular(15),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _bar(60, 12),
                  const SizedBox(height: 8),
                  _bar(double.infinity, 14),
                  const SizedBox(height: 6),
                  _bar(160, 12),
                ],
              ),
            ),
          ],
        ),
      ),
    ),
  );
}
