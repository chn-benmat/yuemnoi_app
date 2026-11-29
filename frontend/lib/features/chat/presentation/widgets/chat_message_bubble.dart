import 'chat_cached_image.dart';
import 'package:flutter/material.dart';
import '../../../../core/constants/colors.dart';
import '../../../booking/domain/entities/booking_request_model.dart';
import '../../domain/entities/chat_message.dart';
import '../../domain/entities/chat_reply_content.dart';
import '../../domain/entities/item_inquiry_data.dart';
import 'booking_request_bubble_card.dart';
import 'chat_avatar.dart';
import 'chat_message_action_sheet.dart';
import 'chat_reply_preview.dart';
import 'chat_stacked_image_card.dart';
import 'item_inquiry_bubble_card.dart';
import '../../domain/entities/rental_queue_card_data.dart';
import 'rental_queue_card.dart';
import 'stacked_images_grid_screen.dart';
import 'swipe_to_reply.dart';

class ChatMessageBubble extends StatelessWidget {
  const ChatMessageBubble({
    super.key,
    required this.message,
    this.quotedMessage,
    this.imageUrls = const [],
    this.otherAvatarAsset,
    this.otherUserName,
    this.isOwner,
    this.showAvatar = false,
    this.deliveryStatus,
    this.isRead = false,
    this.showDeliveryStatus = false,
    this.isFailed = false,
    this.isHighlighted = false,
    this.isReadOnly = false,
    this.onRetry,
    this.onReply,
    this.onEdit,
    this.onDelete,
    this.onQuotedTap,
    this.onSendBookingRequest,
    this.onRetryCustomerRequest,
    this.customerRequestBlockedByRental = false,
    this.customerRequestAvailabilityPending = false,
    this.onRequestRentalQueue,
    this.defaultItemId,
    this.onQueueAction,
    this.queueAlignment,
    this.queueItemImageUrl,
    this.canJoinInvitedQueue = true,
    this.onSendQueuedRequest,
    this.isHandoverCompleted = false,
    this.isReturnCompleted = false,
  });

  final ChatMessage message;
  final ChatMessage? quotedMessage;
  final List<String> imageUrls;
  final String? otherAvatarAsset;
  final String? otherUserName;
  final bool? isOwner;
  final bool showAvatar;
  final String? deliveryStatus;
  final bool isRead;
  final bool showDeliveryStatus;
  final bool isFailed;
  final bool isHighlighted;
  final bool isReadOnly;
  final bool isHandoverCompleted;
  final bool isReturnCompleted;
  final VoidCallback? onRetry;
  final ValueChanged<ChatMessage>? onReply;
  final void Function(ItemInquiryData)? onSendBookingRequest;
  final VoidCallback? onRetryCustomerRequest;
  final bool customerRequestBlockedByRental;
  final bool customerRequestAvailabilityPending;
  final VoidCallback? onRequestRentalQueue;
  final int? defaultItemId;
  final Future<void> Function(String action)? onQueueAction;
  final Alignment? queueAlignment;
  final String? queueItemImageUrl;
  final bool canJoinInvitedQueue;
  final VoidCallback? onSendQueuedRequest;
  final ValueChanged<ChatMessage>? onEdit;
  final ValueChanged<ChatMessage>? onDelete;
  final ValueChanged<String>? onQuotedTap;

  void _showActions(BuildContext context) {
    final effectiveImages = imageUrls.isNotEmpty
        ? imageUrls
        : (message.imageUrl != null && message.imageUrl!.isNotEmpty
              ? [message.imageUrl!]
              : <String>[]);

    ChatMessageActionSheet.show(
      context,
      message: message,
      imageUrls: effectiveImages,
      onReply: isReadOnly ? null : () => onReply?.call(message),
      onEdit: onEdit != null ? () => onEdit?.call(message) : null,
      onDelete: () => onDelete?.call(message),
    );
  }

  @override
  Widget build(BuildContext context) {
    final isMine = message.isMine;
    final queue = RentalQueueCardData.fromMessage(message.message);
    final queueAction = onQueueAction;
    if (queue != null && (queueAction != null || isReadOnly)) {
      return Align(
        alignment:
            queueAlignment ??
            (isMine ? Alignment.centerRight : Alignment.centerLeft),
        child: RentalQueueCard(
          data: queue,
          isOwner: !queue.isRenterView(isSender: isMine),
          onAction: queueAction,
          imageUrl: message.imageUrl?.trim().isNotEmpty == true
              ? message.imageUrl
              : queueItemImageUrl,
          canJoin: canJoinInvitedQueue,
          onSendRequest: onSendQueuedRequest,
        ),
      );
    }
    final replyData = ChatReplyContent.tryParse(message.message);

    final isBooking =
        replyData == null &&
        BookingRequestData.isBookingRequest(message.message);
    if (isBooking) {
      final bookingData = BookingRequestData.fromChatMessage(
        message.message,
        imageUrl: message.imageUrl,
        messageId: message.id,
      );

      if (bookingData != null) {
        final bookingCard = GestureDetector(
          onLongPress: () => _showActions(context),
          child: IgnorePointer(
            ignoring: isReadOnly || message.id.startsWith('temp_'),
            child: BookingRequestBubbleCard(
              message: message,
              bookingData: bookingData,
              senderName: otherUserName,
              isOwner: isOwner,
              isHandoverCompleted: isHandoverCompleted,
              isReturnCompleted: isReturnCompleted,
              onRetryCustomerRequest: onRetryCustomerRequest,
              customerRequestBlockedByRental: customerRequestBlockedByRental,
              customerRequestAvailabilityPending:
                  customerRequestAvailabilityPending,
              onRequestRentalQueue: onRequestRentalQueue,
            ),
          ),
        );

        final statusFailedWidget = isFailed
            ? GestureDetector(
                onTap: onRetry,
                child: const Padding(
                  padding: EdgeInsets.only(right: 6, bottom: 4),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.error_outline_rounded,
                        color: Color(0xFFEF4444),
                        size: 15,
                      ),
                      SizedBox(width: 3),
                      Text(
                        'ส่งไม่สำเร็จ',
                        key: ValueKey('chat-message-failed-status'),
                        style: TextStyle(
                          fontSize: 11,
                          color: Color(0xFFEF4444),
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                  ),
                ),
              )
            : null;

        final statusTextWidget = (isMine && showDeliveryStatus && !isRead)
            ? Padding(
                padding: const EdgeInsets.only(right: 6, bottom: 4),
                child: Text(
                  deliveryStatus ?? 'ส่งแล้ว',
                  key: const ValueKey('chat-message-delivery-status'),
                  style: const TextStyle(
                    fontSize: 11,
                    color: Color(0xFF8A8E92),
                    fontWeight: FontWeight.w400,
                  ),
                ),
              )
            : null;

        final avatarStatusWidget = (isMine && showDeliveryStatus && isRead)
            ? Container(
                key: const ValueKey('chat-message-delivery-status'),
                width: 16,
                height: 16,
                decoration: const BoxDecoration(shape: BoxShape.circle),
                child: ChatAvatar(
                  asset: otherAvatarAsset ?? 'assets/images/user.png',
                  size: 16,
                  showStatus: false,
                ),
              )
            : null;

        final body = isMine
            ? Row(
                mainAxisAlignment: MainAxisAlignment.end,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  ?statusFailedWidget,
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      bookingCard,
                      if (statusTextWidget != null)
                        Padding(
                          padding: const EdgeInsets.only(
                            top: 3,
                            right: 6,
                            bottom: 2,
                          ),
                          child: statusTextWidget,
                        ),
                      if (avatarStatusWidget != null)
                        Padding(
                          padding: const EdgeInsets.only(top: 2, right: 2),
                          child: avatarStatusWidget,
                        ),
                    ],
                  ),
                ],
              )
            : Row(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  if (showAvatar)
                    Padding(
                      padding: const EdgeInsets.only(right: 8, bottom: 2),
                      child: ChatAvatar(
                        asset: otherAvatarAsset ?? 'assets/images/user1.png',
                        size: 28,
                        showStatus: false,
                      ),
                    )
                  else
                    const SizedBox(width: 36),
                  Flexible(child: bookingCard),
                ],
              );

        final bubbleContainer = AnimatedContainer(
          duration: const Duration(milliseconds: 300),
          decoration: BoxDecoration(
            color: isHighlighted
                ? AppColors.primaryColor.withValues(alpha: 0.15)
                : Colors.transparent,
            borderRadius: BorderRadius.circular(16),
          ),
          child: body,
        );

        return SwipeToReply(
          isMine: isMine,
          onReply: () => onReply?.call(message),
          child: bubbleContainer,
        );
      }
    }

    final isInquiry =
        replyData == null && ItemInquiryData.isInquiry(message.message);
    if (isInquiry) {
      final inquiryData = ItemInquiryData.fromChatMessage(
        message.message,
        imageUrl: message.imageUrl,
        defaultItemId: defaultItemId,
      );

      if (inquiryData != null) {
        final inquiryCard = GestureDetector(
          onLongPress: () => _showActions(context),
          child: ItemInquiryBubbleCard(
            message: message,
            inquiryData: inquiryData,
            isOwner: isOwner,
            onSendBookingRequest: onSendBookingRequest,
            onSendQueuedRequest: onSendQueuedRequest,
          ),
        );

        final statusFailedWidget = isFailed
            ? GestureDetector(
                onTap: onRetry,
                child: const Padding(
                  padding: EdgeInsets.only(right: 6, bottom: 4),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.error_outline_rounded,
                        color: Color(0xFFEF4444),
                        size: 15,
                      ),
                      SizedBox(width: 3),
                      Text(
                        'ส่งไม่สำเร็จ',
                        key: ValueKey('chat-message-failed-status'),
                        style: TextStyle(
                          fontSize: 11,
                          color: Color(0xFFEF4444),
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                  ),
                ),
              )
            : null;

        final statusTextWidget = (isMine && showDeliveryStatus && !isRead)
            ? Padding(
                padding: const EdgeInsets.only(right: 6, bottom: 4),
                child: Text(
                  deliveryStatus ?? 'ส่งแล้ว',
                  key: const ValueKey('chat-message-delivery-status'),
                  style: const TextStyle(
                    fontSize: 11,
                    color: Color(0xFF8A8E92),
                    fontWeight: FontWeight.w400,
                  ),
                ),
              )
            : null;

        final avatarStatusWidget = (isMine && showDeliveryStatus && isRead)
            ? Container(
                key: const ValueKey('chat-message-delivery-status'),
                width: 16,
                height: 16,
                decoration: const BoxDecoration(shape: BoxShape.circle),
                child: ChatAvatar(
                  asset: otherAvatarAsset ?? 'assets/images/user.png',
                  size: 16,
                  showStatus: false,
                ),
              )
            : null;

        final body = isMine
            ? Row(
                mainAxisAlignment: MainAxisAlignment.end,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  ?statusFailedWidget,
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      inquiryCard,
                      if (statusTextWidget != null)
                        Padding(
                          padding: const EdgeInsets.only(
                            top: 3,
                            right: 6,
                            bottom: 2,
                          ),
                          child: statusTextWidget,
                        ),
                      if (avatarStatusWidget != null)
                        Padding(
                          padding: const EdgeInsets.only(top: 2, right: 2),
                          child: avatarStatusWidget,
                        ),
                    ],
                  ),
                ],
              )
            : Row(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  if (showAvatar)
                    Padding(
                      padding: const EdgeInsets.only(right: 8, bottom: 2),
                      child: ChatAvatar(
                        asset: otherAvatarAsset ?? 'assets/images/user1.png',
                        size: 28,
                        showStatus: false,
                      ),
                    )
                  else
                    const SizedBox(width: 36),
                  Flexible(child: inquiryCard),
                ],
              );

        final bubbleContainer = AnimatedContainer(
          duration: const Duration(milliseconds: 300),
          decoration: BoxDecoration(
            color: isHighlighted
                ? AppColors.primaryColor.withValues(alpha: 0.15)
                : Colors.transparent,
            borderRadius: BorderRadius.circular(16),
          ),
          child: body,
        );

        return SwipeToReply(
          isMine: isMine,
          onReply: () => onReply?.call(message),
          child: bubbleContainer,
        );
      }
    }

    final effectiveImages = imageUrls.isNotEmpty
        ? imageUrls
        : (message.imageUrl != null && message.imageUrl!.isNotEmpty
              ? [message.imageUrl!]
              : <String>[]);
    final hasImage = effectiveImages.isNotEmpty;
    final actualText = replyData?.text ?? message.message;
    final hasText =
        actualText.isNotEmpty &&
        actualText != '📷 ส่งรูปภาพ' &&
        actualText != '[รูปภาพ]';

    final statusFailedWidget = isFailed
        ? GestureDetector(
            onTap: onRetry,
            child: const Padding(
              padding: EdgeInsets.only(right: 6, bottom: 4),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    Icons.error_outline_rounded,
                    color: Color(0xFFEF4444),
                    size: 15,
                  ),
                  SizedBox(width: 3),
                  Text(
                    'ส่งไม่สำเร็จ',
                    key: ValueKey('chat-message-failed-status'),
                    style: TextStyle(
                      fontSize: 11,
                      color: Color(0xFFEF4444),
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ],
              ),
            ),
          )
        : null;

    final statusTextWidget = (isMine && showDeliveryStatus && !isRead)
        ? Text(
            deliveryStatus ?? 'ส่งแล้ว',
            key: const ValueKey('chat-message-delivery-status'),
            style: const TextStyle(
              fontSize: 11,
              color: Color(0xFF8A8E92),
              fontWeight: FontWeight.w400,
            ),
          )
        : null;

    final avatarStatusWidget = (isMine && showDeliveryStatus && isRead)
        ? Container(
            key: const ValueKey('chat-message-delivery-status'),
            width: 16,
            height: 16,
            decoration: const BoxDecoration(shape: BoxShape.circle),
            child: ChatAvatar(
              asset: otherAvatarAsset ?? 'assets/images/user.png',
              size: 16,
              showStatus: false,
            ),
          )
        : null;

    // ถ้ามีรูปภาพอย่างเดียว (หรือชุดรูปภาพหลายรูปที่ซ้อนกัน) -> แสดงเป็นการ์ดรูปภาพซ้อนกัน 3D Deck of Cards
    if (hasImage && !hasText && replyData == null) {
      final imageCard = ChatStackedImageCard(
        imageUrls: effectiveImages,
        isMine: isMine,
        onLongPress: () => _showActions(context),
        onTap: () {
          if (effectiveImages.length > 1) {
            StackedImagesGridScreen.open(context, imageUrls: effectiveImages);
          } else {
            ChatCachedImage.openFullScreen(
              context,
              imageUrls: effectiveImages,
              initialIndex: 0,
            );
          }
        },
      );

      final body = isMine
          ? Row(
              mainAxisAlignment: MainAxisAlignment.end,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                ?statusFailedWidget,
                Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    imageCard,
                    if (statusTextWidget != null)
                      Padding(
                        padding: const EdgeInsets.only(
                          top: 3,
                          right: 6,
                          bottom: 2,
                        ),
                        child: statusTextWidget,
                      ),
                    if (avatarStatusWidget != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 2, right: 2),
                        child: avatarStatusWidget,
                      ),
                  ],
                ),
              ],
            )
          : Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                if (showAvatar)
                  Padding(
                    padding: const EdgeInsets.only(right: 8, bottom: 2),
                    child: ChatAvatar(
                      asset: otherAvatarAsset ?? 'assets/images/user1.png',
                      size: 28,
                      showStatus: false,
                    ),
                  )
                else
                  const SizedBox(width: 36),
                Flexible(child: imageCard),
              ],
            );

      final bubbleContainer = AnimatedContainer(
        duration: const Duration(milliseconds: 300),
        decoration: BoxDecoration(
          color: isHighlighted
              ? AppColors.primaryColor.withValues(alpha: 0.15)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(16),
        ),
        child: body,
      );

      return SwipeToReply(
        isMine: isMine,
        onReply: () => onReply?.call(message),
        child: bubbleContainer,
      );
    }

    final bubbleContent = Container(
      constraints: BoxConstraints(
        maxWidth: MediaQuery.sizeOf(context).width * 0.72,
      ),
      margin: const EdgeInsets.symmetric(vertical: 2),
      decoration: BoxDecoration(
        color: isMine ? AppColors.primaryColor : const Color(0xFFE4E6EB),
        borderRadius: BorderRadius.only(
          topLeft: const Radius.circular(20),
          topRight: const Radius.circular(20),
          bottomLeft: Radius.circular(isMine ? 20 : 4),
          bottomRight: Radius.circular(isMine ? 4 : 20),
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: isMine
            ? CrossAxisAlignment.end
            : CrossAxisAlignment.start,
        children: [
          if (hasImage)
            GestureDetector(
              onTap: () {
                if (effectiveImages.length > 1) {
                  StackedImagesGridScreen.open(
                    context,
                    imageUrls: effectiveImages,
                  );
                } else {
                  ChatCachedImage.openFullScreen(
                    context,
                    imageUrls: effectiveImages,
                    initialIndex: 0,
                  );
                }
              },
              child: ConstrainedBox(
                constraints: BoxConstraints(
                  maxWidth: MediaQuery.sizeOf(context).width * 0.72,
                  maxHeight: 300,
                ),
                child: ChatCachedImage(
                  imageUrl: effectiveImages.first,
                  fit: BoxFit.contain,
                  placeholder: (context, url) => Container(
                    width: 220,
                    height: 180,
                    color: Colors.black12,
                    child: const Center(
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: AppColors.primaryColor,
                      ),
                    ),
                  ),
                  errorWidget: (context, url, error) => Container(
                    width: 220,
                    height: 140,
                    color: Colors.black12,
                    child: const Icon(Icons.broken_image_rounded, size: 40),
                  ),
                ),
              ),
            ),
          if (hasText)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              child: Text(
                replyData?.text ?? message.message,
                style: TextStyle(
                  color: isMine ? Colors.white : const Color(0xFF1C1E21),
                  fontSize: 15,
                  height: 1.35,
                ),
              ),
            ),
        ],
      ),
    );

    final bubble = GestureDetector(
      onLongPress: () => _showActions(context),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: isMine
            ? CrossAxisAlignment.end
            : CrossAxisAlignment.start,
        children: [
          if (replyData != null)
            ConstrainedBox(
              constraints: BoxConstraints(
                maxWidth: MediaQuery.sizeOf(context).width * 0.62,
              ),
              child: ChatReplyPreview(
                reply: replyData,
                originalMessage: quotedMessage,
                isMine: isMine,
                otherUserName: otherUserName,
                replyTarget:
                    isReadOnly && isMine && replyData.target != 'ตัวเอง'
                    ? otherUserName
                    : null,
                onTap: replyData.quotedMessageId == null || onQuotedTap == null
                    ? null
                    : () => onQuotedTap!(replyData.quotedMessageId!),
              ),
            ),
          bubbleContent,
        ],
      ),
    );

    final body = isMine
        ? Row(
            mainAxisAlignment: MainAxisAlignment.end,
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              ?statusFailedWidget,
              Flexible(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    bubble,
                    if (statusTextWidget != null)
                      Padding(
                        padding: const EdgeInsets.only(
                          top: 3,
                          right: 6,
                          bottom: 2,
                        ),
                        child: statusTextWidget,
                      ),
                    if (avatarStatusWidget != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 2, right: 2),
                        child: avatarStatusWidget,
                      ),
                  ],
                ),
              ),
            ],
          )
        : Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              if (showAvatar)
                Padding(
                  padding: const EdgeInsets.only(right: 8, bottom: 2),
                  child: ChatAvatar(
                    asset: otherAvatarAsset ?? 'assets/images/user1.png',
                    size: 28,
                    showStatus: false,
                  ),
                )
              else
                const SizedBox(width: 36),
              Flexible(child: bubble),
            ],
          );

    final bubbleContainer = AnimatedContainer(
      duration: const Duration(milliseconds: 300),
      decoration: BoxDecoration(
        color: isHighlighted
            ? AppColors.primaryColor.withValues(alpha: 0.15)
            : Colors.transparent,
        borderRadius: BorderRadius.circular(16),
      ),
      child: body,
    );

    return SwipeToReply(
      isMine: isMine,
      onReply: () => onReply?.call(message),
      child: bubbleContainer,
    );
  }
}
