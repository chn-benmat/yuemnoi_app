import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../../../core/constants/colors.dart';
import '../../domain/entities/rental_queue_card_data.dart';
import 'chat_cached_image.dart';

const _queueInk = Color(0xFF24163B);
const _queueMuted = Color(0xFF645B70);
const _queueTint = Color(0xFFF3ECFC);

class RentalQueueCard extends StatefulWidget {
  const RentalQueueCard({
    super.key,
    required this.data,
    required this.isOwner,
    required this.onAction,
    this.imageUrl,
    this.canJoin = true,
    this.onSendRequest,
  });

  final RentalQueueCardData data;
  final String? imageUrl;
  final bool isOwner;
  final Future<void> Function(String action)? onAction;
  final bool canJoin;
  final VoidCallback? onSendRequest;

  @override
  State<RentalQueueCard> createState() => _RentalQueueCardState();
}

class _RentalQueueCardState extends State<RentalQueueCard> {
  bool _busy = false;

  Future<void> _perform(String action) async {
    setState(() => _busy = true);
    try {
      await widget.onAction?.call(action);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = widget.data;
    final owner = widget.isOwner;
    final (status, icon) = switch (data.status) {
      RentalQueueStatus.invited => (
        owner ? 'รอผู้เช่าเข้าคิว' : 'เจ้าของชวนคุณเข้าคิว',
        Icons.mark_email_unread_outlined,
      ),
      RentalQueueStatus.waiting => ('รออุปกรณ์คืน', Icons.schedule_rounded),
      RentalQueueStatus.paused => (
        'อุปกรณ์พักให้เช่าชั่วคราว',
        Icons.pause_circle_outline_rounded,
      ),
      RentalQueueStatus.ready => (
        owner ? 'กันอุปกรณ์ให้คิวนี้แล้ว' : 'อุปกรณ์พร้อมให้เช่าต่อ',
        Icons.bolt_rounded,
      ),
      RentalQueueStatus.accepted => (
        owner ? 'ผู้เช่ายืนยันสิทธิ์แล้ว' : 'ยืนยันสิทธิ์แล้ว ส่งคำขอเช่าได้',
        Icons.check_circle_outline_rounded,
      ),
      RentalQueueStatus.booked => ('จองเช่าสำเร็จ', Icons.verified_outlined),
      RentalQueueStatus.left => ('ออกจากคิวแล้ว', Icons.logout_rounded),
      RentalQueueStatus.expired => (
        'หมดเวลายืนยันการเช่า',
        Icons.timer_off_outlined,
      ),
    };
    final (statusBackground, statusForeground) = switch (data.status) {
      RentalQueueStatus.ready ||
      RentalQueueStatus.accepted ||
      RentalQueueStatus.booked => (
        const Color(0xFFE4F8EE),
        const Color(0xFF15563D),
      ),
      RentalQueueStatus.left ||
      RentalQueueStatus.expired ||
      RentalQueueStatus.paused => (const Color(0xFFF2EFF4), _queueMuted),
      _ => (_queueTint, AppColors.primaryColor),
    };
    final canLeave =
        !owner &&
        switch (data.status) {
          RentalQueueStatus.waiting ||
          RentalQueueStatus.paused ||
          RentalQueueStatus.ready ||
          RentalQueueStatus.accepted => true,
          _ => false,
        };
    final String? action = switch (data.status) {
      RentalQueueStatus.invited when !owner && widget.canJoin => 'join',
      RentalQueueStatus.ready when !owner => 'accept',
      _ => null,
    };
    final date = DateFormat('dd/MM/yyyy HH:mm');
    final numberFormat = NumberFormat.decimalPattern();
    final rates = data.displayRates;
    final styles = Theme.of(context).textTheme;
    final showRequest = !owner && data.status == RentalQueueStatus.accepted;
    final primaryAction = switch (action) {
      final String action when widget.onAction != null => (
        action == 'join' ? 'ขอคิวเช่าต่อ' : 'ยืนยันสิทธิ์และนัดรับ',
        () => _perform(action),
      ),
      _ when showRequest && widget.onSendRequest != null => (
        'ส่งคำขอเช่า',
        widget.onSendRequest!,
      ),
      _ => null,
    };
    return Container(
      width: 310,
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border.all(color: const Color(0xFFE5DCEF)),
        borderRadius: BorderRadius.circular(22),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              RentalQueueItemPhoto(imageUrl: widget.imageUrl, size: 68),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'คิวเช่าต่อ',
                      style: styles.labelMedium?.copyWith(
                        color: AppColors.primaryColor,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      data.name,
                      style: styles.titleMedium?.copyWith(
                        color: _queueInk,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (rates.hourly != null || rates.daily != null) ...[
            const SizedBox(height: 10),
            DefaultTextStyle.merge(
              style: styles.bodySmall?.copyWith(color: _queueMuted),
              child: Wrap(
                spacing: 12,
                runSpacing: 4,
                children: [
                  if (rates.hourly case final hourly?)
                    Text('${numberFormat.format(hourly)} บาท / ชั่วโมง'),
                  if (rates.daily case final daily?)
                    Text('${numberFormat.format(daily)} บาท / วัน'),
                ],
              ),
            ),
          ],
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 10),
            decoration: BoxDecoration(
              color: statusBackground,
              borderRadius: BorderRadius.circular(14),
            ),
            child: Row(
              children: [
                Icon(icon, size: 21, color: statusForeground),
                const SizedBox(width: 8),
                Expanded(
                  child: DefaultTextStyle.merge(
                    style: styles.labelLarge?.copyWith(
                      color: statusForeground,
                      fontWeight: FontWeight.w600,
                    ),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        if ((data.status, data.position) case (
                          RentalQueueStatus.waiting,
                          final int position,
                        ))
                          DecoratedBox(
                            decoration: const ShapeDecoration(
                              color: Colors.white,
                              shape: StadiumBorder(),
                            ),
                            child: Padding(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 8,
                                vertical: 3,
                              ),
                              child: Text('คิวที่ $position'),
                            ),
                          ),
                        Text(status),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
          if (data.dueAt case final due?)
            _QueueTime(
              icon: Icons.event_outlined,
              label: 'คาดว่าจะคืน',
              time: date.format(due.toLocal()),
            ),
          if (data.expiresAt case final expires?)
            _QueueTime(
              icon: Icons.timer_outlined,
              label: data.status == RentalQueueStatus.accepted
                  ? 'สิทธิ์หมดเวลา'
                  : 'ยืนยันภายใน',
              time: date.format(expires.toLocal()),
            ),
          if (primaryAction case (final label, final onPressed)) ...[
            const SizedBox(height: 10),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.primaryColor,
                foregroundColor: Colors.white,
                minimumSize: const Size.fromHeight(44),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
              ),
              onPressed: _busy ? null : onPressed,
              child: Text(label, textAlign: TextAlign.center),
            ),
          ],
          if (canLeave && widget.onAction != null)
            Align(
              alignment: AlignmentDirectional.centerEnd,
              child: TextButton(
                style: TextButton.styleFrom(foregroundColor: _queueMuted),
                onPressed: _busy ? null : () => _perform('leave'),
                child: const Text('ออกจากคิว'),
              ),
            ),
        ],
      ),
    );
  }
}

class _QueueTime extends StatelessWidget {
  const _QueueTime({
    required this.icon,
    required this.label,
    required this.time,
  });

  final IconData icon;
  final String label;
  final String time;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodySmall;
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: _queueMuted, size: 16),
          const SizedBox(width: 8),
          Expanded(
            child: Wrap(
              spacing: 6,
              runSpacing: 2,
              children: [
                Text(label, style: style?.copyWith(color: _queueMuted)),
                Text(
                  time,
                  style: style?.copyWith(
                    color: _queueInk,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class RentalQueueItemPhoto extends StatelessWidget {
  const RentalQueueItemPhoto({super.key, this.imageUrl, required this.size});

  final String? imageUrl;
  final double size;

  @override
  Widget build(BuildContext context) {
    final url = imageUrl?.trim();
    final placeholder = ColoredBox(
      color: _queueTint,
      child: Center(
        child: Icon(
          Icons.inventory_2_outlined,
          color: AppColors.primaryColor,
          size: size * 0.38,
        ),
      ),
    );
    return ExcludeSemantics(
      child: ClipRRect(
        borderRadius: BorderRadius.circular(12),
        child: SizedBox.square(
          dimension: size,
          child: url == null || url.isEmpty
              ? placeholder
              : ChatCachedImage(
                  imageUrl: url,
                  fit: BoxFit.cover,
                  placeholder: (_, _) => placeholder,
                  errorWidget: (_, _, _) => placeholder,
                ),
        ),
      ),
    );
  }
}
