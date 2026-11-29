import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/core/models/pickup_location.dart';
import 'package:frontend/core/navigation/app_routes.dart';
import 'package:frontend/core/network/auth_session.dart';
import 'package:frontend/features/booking/domain/entities/booking_request_model.dart';
import 'package:frontend/features/booking/presentation/pages/booking_request_page.dart';
import 'package:frontend/features/chat/data/datasources/rental_queue_remote_data_source.dart';
import 'package:frontend/features/chat/domain/entities/chat_conversation.dart';
import 'package:frontend/features/chat/domain/entities/chat_message.dart';
import 'package:frontend/features/chat/domain/entities/item_inquiry_data.dart';
import 'package:frontend/features/chat/domain/usecases/send_chat_message_usecase.dart';
import 'package:frontend/features/chat/domain/usecases/stream_messages_usecase.dart';
import 'package:frontend/features/chat/presentation/bloc/chat_detail_bloc.dart';
import 'package:frontend/features/chat/presentation/pages/chat_detail.dart';
import 'package:frontend/features/chat/presentation/widgets/chat_cached_image.dart';
import 'package:frontend/features/chat/presentation/widgets/item_inquiry_bubble_card.dart';
import 'package:frontend/features/chat/presentation/widgets/rental_queue_card.dart';
import 'package:frontend/features/item_detail/domain/entities/item_detail.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:mocktail/mocktail.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _MockStreamMessages extends Mock implements StreamMessagesUseCase {}

class _MockSendMessage extends Mock implements SendChatMessageUseCase {}

class _MockRentalQueue extends Mock implements RentalQueueRemoteDataSource {}

void main() {
  for (final (hasInquiry, hasConfirmedRental) in [
    (true, false),
    (false, false),
    (true, true),
  ]) {
    testWidgets(
      hasConfirmedRental
          ? 'the confirmed renter keeps their booking without a queue prompt'
          : 'rental event shows the occupied notice (existing inquiry: $hasInquiry)',
      (tester) async {
        SharedPreferences.setMockInitialValues({});
        AuthSession.saveAccessToken('test-token');
        addTearDown(AuthSession.clear);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        tester.view.physicalSize = Size(400, hasConfirmedRental ? 1500 : 850);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        const imageUrl = 'https://example.test/table.jpg';
        final conversation = ChatConversation(
          id: hasConfirmedRental ? 'customer-a-room' : 'customer-b-room',
          otherUserId: 'item-owner',
          name: 'ผู้ปล่อยเช่า',
          role: ChatParticipantRole.owner,
          avatarAsset: '',
          preview: '',
          timeLabel: '',
          itemId: 1,
          itemName: 'โต๊ะ',
          itemImageUrl: imageUrl,
        );
        final stream = StreamController<List<ChatMessage>>();
        addTearDown(stream.close);
        final rentalChanges = StreamController<void>.broadcast();
        addTearDown(rentalChanges.close);
        final messages = _MockStreamMessages();
        when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
        final bloc = ChatDetailBloc(
          streamMessages: messages,
          sendMessage: _MockSendMessage(),
        );
        addTearDown(bloc.close);
        final queue = _MockRentalQueue();
        var occupied = hasConfirmedRental;
        var joined = false;
        when(() => queue.listItems(conversation.id)).thenAnswer(
          (_) async => occupied && !joined && !hasConfirmedRental
              ? [(id: 1, name: 'โต๊ะ')]
              : [],
        );
        when(
          () => queue.runAction(conversation.id, 'request', itemId: 1),
        ).thenAnswer((_) async {
          joined = true;
          return {'message_id': 20};
        });

        await tester.pumpWidget(
          MaterialApp(
            home: ChatDetailScreen(
              conversation: conversation,
              chatDetailBloc: bloc,
              rentalQueueSource: queue,
              getUnavailableRentalItemIds: (ids) async => {
                if (occupied && ids.contains(1)) 1,
              },
              watchRentalAvailabilityChanges: (itemId) =>
                  itemId == 1 ? rentalChanges.stream : const Stream.empty(),
            ),
          ),
        );
        final start = DateTime.now().add(const Duration(days: 1));
        stream.add([
          if (hasInquiry)
            for (final (id, name) in [(1, 'โต๊ะ'), (2, 'เลนส์')])
              ChatMessage(
                id: '$id',
                conversationId: conversation.id,
                senderId: hasConfirmedRental ? 'customer-a' : 'customer-b',
                message: ItemInquiryData(
                  itemId: id,
                  itemName: name,
                ).toChatMessagePayload(),
                createdAt: DateTime.utc(2026, 11, 27, 10, id),
                isMine: true,
              ),
          if (hasConfirmedRental)
            ChatMessage(
              id: '3',
              conversationId: conversation.id,
              senderId: conversation.otherUserId,
              message: BookingRequestData(
                item: BookingItemInfo.defaultMockItem.copyWith(
                  id: 1,
                  title: 'โต๊ะ',
                  imageUrl: '',
                ),
                startDate: start,
                endDate: start.add(const Duration(days: 1)),
                startTime: const TimeOfDay(hour: 9, minute: 0),
                endTime: const TimeOfDay(hour: 9, minute: 0),
                location: 'จุดนัดรับ',
                bookingId: 25,
                status: 'confirmed',
              ).toChatMessagePayload(),
              createdAt: DateTime.utc(2026, 11, 27, 10, 3),
              isMine: false,
            ),
        ]);
        await tester.pumpAndSettle();
        final tableInquiry = find.byWidgetPredicate(
          (widget) =>
              widget is ItemInquiryBubbleCard && widget.inquiryData.itemId == 1,
        );
        if (hasConfirmedRental) {
          rentalChanges.add(null);
          await tester.pumpAndSettle();
          expect(tableInquiry, findsOneWidget);
          expect(find.text('ยืนยันคำขอเช่าเรียบร้อยแล้ว'), findsOneWidget);
          expect(find.text('ขอคิวเช่าต่อ'), findsNothing);
          expect(find.textContaining('กรุณาต่อคิวเพื่อเช่าต่อ'), findsNothing);
          await tester.pumpWidget(const SizedBox.shrink());
          return;
        }
        expect(tableInquiry, hasInquiry ? findsOneWidget : findsNothing);
        expect(find.textContaining('กรุณาต่อคิวเพื่อเช่าต่อ'), findsNothing);
        occupied = true;
        rentalChanges.add(null);
        await tester.pumpAndSettle();
        if (hasInquiry) {
          expect(find.byType(ItemInquiryBubbleCard), findsOneWidget);
          expect(find.text('เลนส์'), findsOneWidget);
        }

        expect(tableInquiry, findsNothing);
        final notice = find.textContaining('กรุณาต่อคิวเพื่อเช่าต่อ');
        expect(notice, findsOneWidget);
        expect(
          tester.widget<ChatCachedImage>(find.byType(ChatCachedImage)).imageUrl,
          imageUrl,
        );
        await tester.tap(find.text('ขอคิวเช่าต่อ'));
        await tester.pumpAndSettle();
        final itemRow = find.widgetWithText(ListTile, 'โต๊ะ');
        expect(
          tester
              .widget<ChatCachedImage>(
                find.descendant(
                  of: itemRow,
                  matching: find.byType(ChatCachedImage),
                ),
              )
              .imageUrl,
          imageUrl,
        );
        await tester.tap(itemRow);
        await tester.pumpAndSettle();
        verify(
          () => queue.runAction(conversation.id, 'request', itemId: 1),
        ).called(1);
        expect(tableInquiry, findsNothing);
        expect(find.text('ขอคิวเช่าต่อ'), findsNothing);

        if (hasInquiry) {
          occupied = false;
          rentalChanges.add(null);
          await tester.pumpAndSettle();
          expect(tableInquiry, findsOneWidget);
        }
        await tester.pumpWidget(const SizedBox.shrink());
        expect(rentalChanges.hasListener, isFalse);
      },
    );
  }

  testWidgets('the promoted queue card moves below its ready notice', (
    tester,
  ) async {
    await initializeDateFormatting('th');
    SharedPreferences.setMockInitialValues({});
    AuthSession.saveAccessToken('test-token');
    addTearDown(AuthSession.clear);
    tester.view.physicalSize = const Size(800, 1400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    const conversation = ChatConversation(
      id: 'queue-ready-room',
      otherUserId: 'item-owner',
      name: 'ผู้ปล่อยเช่า',
      role: ChatParticipantRole.renter,
      avatarAsset: '',
      preview: '',
      timeLabel: '',
    );
    final stream = StreamController<List<ChatMessage>>();
    addTearDown(stream.close);
    final messages = _MockStreamMessages();
    when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
    final bloc = ChatDetailBloc(
      streamMessages: messages,
      sendMessage: _MockSendMessage(),
    );
    addTearDown(bloc.close);
    final queue = _MockRentalQueue();
    final acceptQueue = Completer<Map<String, dynamic>>();
    when(() => queue.listItems(conversation.id)).thenAnswer((_) async => []);
    when(
      () => queue.runAction(conversation.id, 'accept', messageId: 10),
    ).thenAnswer((_) => acceptQueue.future);
    ChatMessage message(int id, String content, {bool isMine = true}) =>
        ChatMessage(
          id: '$id',
          conversationId: conversation.id,
          senderId: isMine ? 'customer' : conversation.otherUserId,
          message: content,
          createdAt: DateTime.utc(2026, 11, 27, 9, id),
          isMine: isMine,
        );
    final waiting = message(
      10,
      '{"rentalQueue":{"itemId":8,"name":"กล้อง","status":"waiting",'
      '"position":1,"requestedByRenter":true}}',
    );
    final otherQueue = message(
      11,
      '{"rentalQueue":{"itemId":9,"name":"เลนส์","status":"waiting",'
      '"position":1,"requestedByRenter":true}}',
    );
    const noticeText =
        'อุปกรณ์พร้อมให้เช่าต่อแล้ว กรุณายืนยันสิทธิ์ในการ์ดคิวภายใน 24 ชั่วโมง';
    final notice = message(12, noticeText, isMine: false);
    final ready = message(
      10,
      '{"rentalQueue":{"itemId":8,"name":"กล้อง","status":"ready",'
      '"requestedByRenter":true,"readyMessageId":"12"}}',
    );

    final router = GoRouter(
      routes: [
        GoRoute(
          path: '/',
          builder: (_, _) => ChatDetailScreen(
            conversation: conversation,
            chatDetailBloc: bloc,
            rentalQueueSource: queue,
            fetchItemDetail: (itemId) async => ItemDetail(
              id: itemId,
              owner: const ItemOwner(
                userId: 'item-owner',
                displayName: 'ผู้ปล่อยเช่า',
                imageUrl: '',
              ),
              name: 'กล้อง',
              imageUrls: const [],
              description: '',
              category: '',
              price: 50,
              additionalDailyPrice: 1000,
              status: 'available',
              isRentalQueueHeld: true,
              rentalType: 'รายชั่วโมง',
              reviews: const [],
              isOwner: false,
              pickupLocation: const PickupLocation(
                name: 'จุดนัดรับ',
                address: 'กรุงเทพฯ',
                latitude: 13.7,
                longitude: 100.5,
              ),
            ),
          ),
        ),
        GoRoute(
          path: AppRoutes.booking,
          builder: (_, state) => BookingRequestPage(
            initialData: state.extra as BookingRequestData,
          ),
        ),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(MaterialApp.router(routerConfig: router));
    stream.add([waiting, otherQueue]);
    await tester.pumpAndSettle();
    final camera = find.text('กล้อง');
    final lens = find.text('เลนส์');
    expect(tester.getTopLeft(camera).dy, lessThan(tester.getTopLeft(lens).dy));

    stream.add([ready, otherQueue]);
    await tester.pumpAndSettle();
    expect(camera, findsOneWidget);

    stream.add([ready, otherQueue, notice]);
    await tester.pumpAndSettle();
    final noticeTextFinder = find.text(noticeText);
    expect(find.byType(RentalQueueCard), findsNWidgets(2));
    expect(camera, findsOneWidget);
    expect(find.text('รออุปกรณ์คืน'), findsOneWidget);
    expect(find.text('คิวที่ 1'), findsOneWidget);
    expect(
      tester.getBottomLeft(lens).dy,
      lessThan(tester.getTopLeft(noticeTextFinder).dy),
    );
    expect(
      tester.getBottomLeft(noticeTextFinder).dy,
      lessThan(tester.getTopLeft(camera).dy),
    );
    await tester.tap(find.text('ยืนยันสิทธิ์และนัดรับ'));
    await tester.pumpAndSettle();
    verify(
      () => queue.runAction(conversation.id, 'accept', messageId: 10),
    ).called(1);
    expect(find.byType(BookingRequestPage), findsNothing);

    final beforeOpening = DateTime.now();
    acceptQueue.complete({'message_id': 10});
    await tester.pumpAndSettle();
    expect(find.text('คำขอการเช่า'), findsOneWidget);
    final requestPage = tester.widget<BookingRequestPage>(
      find.byType(BookingRequestPage),
    );
    expect(requestPage.initialData?.item.id, 8);
    expect(requestPage.initialData?.conversationId, conversation.id);
    expect(requestPage.initialData?.rentalQueueMessageId, 10);
    expect(requestPage.initialData?.isCustomerRequest, isTrue);
    final data = requestPage.initialData!;
    final timeUntilStart = data.requestStartAt.difference(beforeOpening);
    expect(timeUntilStart.inMilliseconds, inInclusiveRange(1, 120000));
    expect(data.requestEndAt.isAfter(data.requestStartAt), isTrue);
    expect(find.text('ส่งคำขอการเช่า'), findsOneWidget);

    stream.add([
      message(
        10,
        '{"rentalQueue":{"itemId":8,"name":"กล้อง","status":"accepted",'
        '"requestedByRenter":true,"readyMessageId":"12",'
        '"acceptedAt":"2026-11-27T09:13:00Z"}}',
      ),
      otherQueue,
      notice,
    ]);
    await tester.pumpAndSettle();
    router.pop();
    await tester.pumpAndSettle();
    expect(
      tester.getTopLeft(camera).dy,
      greaterThan(tester.getBottomLeft(noticeTextFinder).dy),
    );
    expect(find.text('ส่งคำขอเช่า'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'reopening after pickup expiry moves the queued request to the new inquiry',
    (tester) async {
      await initializeDateFormatting('th');
      SharedPreferences.setMockInitialValues({});
      AuthSession.saveAccessToken('test-token');
      addTearDown(AuthSession.clear);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      tester.view.physicalSize = const Size(800, 1400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      const conversation = ChatConversation(
        id: 'reopened-queue-room',
        otherUserId: 'item-owner',
        name: 'ผู้ปล่อยเช่า',
        role: ChatParticipantRole.owner,
        avatarAsset: '',
        preview: '',
        timeLabel: '',
        itemId: 8,
      );
      final stream = StreamController<List<ChatMessage>>();
      addTearDown(stream.close);
      final messages = _MockStreamMessages();
      when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
      final bloc = ChatDetailBloc(
        streamMessages: messages,
        sendMessage: _MockSendMessage(),
      );
      addTearDown(bloc.close);
      final queue = _MockRentalQueue();
      when(() => queue.listItems(conversation.id)).thenAnswer((_) async => []);
      final now = DateTime.now().toUtc();
      final acceptedAt = now.subtract(const Duration(hours: 2));
      final expiresAt = now.add(const Duration(hours: 22));
      ChatMessage message(int id, String content, DateTime createdAt) =>
          ChatMessage(
            id: '$id',
            conversationId: conversation.id,
            senderId: 'customer',
            message: content,
            createdAt: createdAt,
            isMine: true,
          );
      const inquiry = ItemInquiryData(itemId: 8, itemName: 'กล้อง');
      final renewed = message(
        13,
        inquiry.withPreviousBookingId(25).toChatMessagePayload(),
        now,
      );
      final router = GoRouter(
        routes: [
          GoRoute(
            path: '/',
            builder: (_, _) => ChatDetailScreen(
              conversation: conversation,
              chatDetailBloc: bloc,
              rentalQueueSource: queue,
              getUnavailableRentalItemIds: (ids) async => ids.intersection({8}),
              fetchItemDetail: (itemId) async => ItemDetail(
                id: itemId,
                owner: const ItemOwner(
                  userId: 'item-owner',
                  displayName: 'ผู้ปล่อยเช่า',
                  imageUrl: '',
                ),
                name: 'กล้อง',
                imageUrls: const [],
                description: '',
                category: '',
                price: 50,
                status: 'available',
                isRentalQueueHeld: true,
                rentalType: 'รายชั่วโมง',
                reviews: const [],
                isOwner: false,
                pickupLocation: const PickupLocation(
                  name: 'จุดนัดรับ',
                  address: 'กรุงเทพฯ',
                  latitude: 13.7,
                  longitude: 100.5,
                ),
              ),
            ),
          ),
          GoRoute(
            path: AppRoutes.booking,
            builder: (_, state) => BookingRequestPage(
              initialData: state.extra as BookingRequestData,
            ),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(MaterialApp.router(routerConfig: router));
      stream.add([
        message(9, inquiry.toChatMessagePayload(), acceptedAt),
        message(
          10,
          '{"rentalQueue":{"itemId":8,"name":"กล้อง","status":"accepted",'
          '"requestedByRenter":true,"acceptedAt":"${acceptedAt.toIso8601String()}",'
          '"expiresAt":"${expiresAt.toIso8601String()}"}}',
          acceptedAt,
        ),
        renewed,
      ]);
      await tester.pumpAndSettle();

      expect(find.byType(RentalQueueCard), findsOneWidget);
      expect(find.text('ส่งคำขอเช่า'), findsNothing);
      final inquiryCard = find.byType(ItemInquiryBubbleCard);
      final details = find.descendant(
        of: inquiryCard,
        matching: find.text('ดูรายละเอียดอุปกรณ์'),
      );
      final sendRequest = find.descendant(
        of: inquiryCard,
        matching: find.text('ส่งคำขอการเช่า'),
      );
      expect(inquiryCard, findsOneWidget);
      expect(sendRequest, findsOneWidget);
      expect(
        tester.getTopLeft(sendRequest).dy,
        greaterThan(tester.getBottomLeft(details).dy),
      );

      await tester.tap(sendRequest);
      await tester.pumpAndSettle();
      final data = tester
          .widget<BookingRequestPage>(find.byType(BookingRequestPage))
          .initialData!;
      expect(data.item.id, 8);
      expect(data.rentalQueueMessageId, 10);
      expect(data.isCustomerRequest, isTrue);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  for (final isOwner in [true, false]) {
    testWidgets('pending request follows occupancy (owner: $isOwner)', (
      tester,
    ) async {
      await initializeDateFormatting('th');
      SharedPreferences.setMockInitialValues({});
      AuthSession.saveAccessToken('test-token');
      addTearDown(AuthSession.clear);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      tester.view.physicalSize = const Size(800, 1700);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final conversation = ChatConversation(
        id: 'occupied-room-$isOwner',
        otherUserId: isOwner ? 'customer-b' : 'item-owner',
        name: isOwner ? 'ลูกค้า B' : 'ผู้ปล่อยเช่า',
        role: isOwner ? ChatParticipantRole.owner : ChatParticipantRole.renter,
        avatarAsset: '',
        preview: '',
        timeLabel: '',
      );
      final stream = StreamController<List<ChatMessage>>();
      addTearDown(stream.close);
      final messages = _MockStreamMessages();
      when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
      final bloc = ChatDetailBloc(
        streamMessages: messages,
        sendMessage: _MockSendMessage(),
      );
      addTearDown(bloc.close);
      final queue = _MockRentalQueue();
      var occupied = false;
      var queueHeld = false;
      var joined = false;
      when(() => queue.listItems(conversation.id)).thenAnswer(
        (_) async =>
            !isOwner && occupied && !joined ? [(id: 1, name: 'กล้อง A')] : [],
      );
      when(
        () => queue.runAction(conversation.id, 'request', itemId: 1),
      ).thenAnswer((_) async {
        joined = true;
        return {'message_id': 40};
      });

      final now = DateTime.now();
      ChatMessage request(int id, String title) => ChatMessage(
        id: '${30 + id}',
        conversationId: conversation.id,
        senderId: 'customer-b',
        message: BookingRequestData(
          item: BookingItemInfo.defaultMockItem.copyWith(
            id: id,
            title: title,
            imageUrl: '',
          ),
          startDate: now.add(const Duration(days: 1)),
          endDate: now.add(const Duration(days: 2)),
          startTime: const TimeOfDay(hour: 9, minute: 0),
          endTime: const TimeOfDay(hour: 9, minute: 0),
          location: 'จุดนัดรับ',
          bookingId: 20 + id,
          status: 'pending',
          isCustomerRequest: true,
        ).toChatMessagePayload(),
        createdAt: now.add(Duration(seconds: id)),
        isMine: !isOwner,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: ChatDetailScreen(
            conversation: conversation,
            chatDetailBloc: bloc,
            rentalQueueSource: queue,
            getUnavailableRentalItemIds: (ids) async =>
                occupied || queueHeld ? {1} : {},
          ),
        ),
      );
      stream.add([request(1, 'กล้อง A'), request(2, 'เลนส์ B')]);
      await tester.pumpAndSettle();
      final requestAction = find.text(
        isOwner ? 'ตรวจสอบและยืนยันคำขอเช่า' : 'แก้ไขรายละเอียด',
      );
      final queuePrompt = find.text('ชวนเข้าคิวเช่าต่อ');
      expect(requestAction, findsNWidgets(2));
      expect(queuePrompt, findsNothing);

      occupied = true;
      await tester.pump(const Duration(seconds: 30));
      await tester.pumpAndSettle();
      expect(requestAction, findsOneWidget);
      expect(queuePrompt, isOwner ? findsNothing : findsOneWidget);

      if (!isOwner) {
        await tester.tap(queuePrompt);
        await tester.pumpAndSettle();
        verify(
          () => queue.runAction(conversation.id, 'request', itemId: 1),
        ).called(1);
        expect(queuePrompt, findsNothing);
        expect(requestAction, findsOneWidget);
      }

      occupied = false;
      queueHeld = true;
      await tester.pump(const Duration(seconds: 30));
      await tester.pumpAndSettle();
      expect(requestAction, findsOneWidget);
      expect(queuePrompt, findsNothing);

      queueHeld = false;
      await tester.pump(const Duration(seconds: 30));
      await tester.pumpAndSettle();
      expect(requestAction, findsNWidgets(2));
      expect(queuePrompt, findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  testWidgets('a saved customer request replaces the preceding inquiry only', (
    tester,
  ) async {
    await initializeDateFormatting('th');
    SharedPreferences.setMockInitialValues({});
    AuthSession.saveAccessToken('test-token');
    addTearDown(AuthSession.clear);
    tester.view.physicalSize = const Size(800, 1800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    const conversation = ChatConversation(
      id: 'request-room',
      otherUserId: 'item-owner',
      name: 'ผู้ปล่อยเช่า',
      role: ChatParticipantRole.renter,
      avatarAsset: '',
      preview: '',
      timeLabel: '',
    );
    final stream = StreamController<List<ChatMessage>>();
    addTearDown(stream.close);
    final messages = _MockStreamMessages();
    when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
    final bloc = ChatDetailBloc(
      streamMessages: messages,
      sendMessage: _MockSendMessage(),
    );
    addTearDown(bloc.close);
    final queue = _MockRentalQueue();
    when(() => queue.listItems(conversation.id)).thenAnswer((_) async => []);
    final now = DateTime.now();
    ChatMessage message(String id, String text, int minute) => ChatMessage(
      id: id,
      conversationId: conversation.id,
      senderId: 'customer',
      message: text,
      createdAt: now.add(Duration(minutes: minute)),
      isMine: true,
    );
    const tableInquiry = ItemInquiryData(itemId: 1, itemName: 'โต๊ะ');
    final inquiry = message('10', tableInquiry.toChatMessagePayload(), 0);
    final otherInquiry = message(
      '11',
      const ItemInquiryData(
        itemId: 2,
        itemName: 'กล้อง',
      ).toChatMessagePayload(),
      1,
    );
    final request = BookingRequestData(
      item: BookingItemInfo.defaultMockItem.copyWith(
        title: 'โต๊ะ',
        imageUrl: '',
      ),
      startDate: now.add(const Duration(days: 1)),
      endDate: now.add(const Duration(days: 2)),
      startTime: const TimeOfDay(hour: 9, minute: 0),
      endTime: const TimeOfDay(hour: 9, minute: 0),
      location: 'จุดนัดรับ',
      bookingId: 25,
      status: 'pending',
      isCustomerRequest: true,
    );

    await tester.pumpWidget(
      MaterialApp(
        home: ChatDetailScreen(
          conversation: conversation,
          chatDetailBloc: bloc,
          rentalQueueSource: queue,
        ),
      ),
    );
    stream.add([inquiry, otherInquiry]);
    await tester.pumpAndSettle();
    expect(find.byType(ItemInquiryBubbleCard), findsNWidgets(2));
    final renewedInquiry = message(
      '13',
      tableInquiry.withPreviousBookingId(25).toChatMessagePayload(),
      3,
    );
    stream.add([
      inquiry,
      otherInquiry,
      message('12', request.toChatMessagePayload(), 2),
    ]);
    await tester.pumpAndSettle();
    expect(find.byType(ItemInquiryBubbleCard), findsOneWidget);
    expect(find.text('กล้อง'), findsOneWidget);
    expect(find.text('แก้ไขรายละเอียด'), findsOneWidget);
    stream.add([
      inquiry,
      otherInquiry,
      message(
        '12',
        request.copyWith(status: 'cancelled').toChatMessagePayload(),
        2,
      ),
      renewedInquiry,
    ]);
    await tester.pumpAndSettle();
    expect(find.byType(ItemInquiryBubbleCard), findsNWidgets(2));
    expect(find.text('แก้ไขรายละเอียด'), findsNothing);
    expect(find.text('ส่งคำขอเช่าใหม่'), findsOneWidget);

    // เซิร์ฟเวอร์ลบคำขอที่หมดเวลาออกเมื่อส่งข้อความสอบถามรอบใหม่
    stream.add([inquiry, otherInquiry, renewedInquiry]);
    await tester.pumpAndSettle();
    final visibleInquiries = tester
        .widgetList<ItemInquiryBubbleCard>(find.byType(ItemInquiryBubbleCard))
        .map((card) => card.message.id);
    expect(visibleInquiries, unorderedEquals(['11', '13']));
    expect(
      find.descendant(
        of: find.byWidgetPredicate(
          (widget) =>
              widget is ItemInquiryBubbleCard && widget.message.id == '13',
        ),
        matching: find.text('ส่งคำขอเช่าอุปกรณ์นี้'),
      ),
      findsOneWidget,
    );
    await tester.pumpWidget(const SizedBox.shrink());
  });

  for (final viewerIsOwner in [false, true]) {
    testWidgets(
      'a renewed inquiry stays visible when availability changes (owner: $viewerIsOwner)',
      (tester) async {
        await initializeDateFormatting('th');
        SharedPreferences.setMockInitialValues({});
        AuthSession.saveAccessToken('test-token');
        addTearDown(AuthSession.clear);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        tester.view.physicalSize = const Size(800, 1800);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final conversation = ChatConversation(
          id: 'completed-queue-$viewerIsOwner',
          otherUserId: viewerIsOwner ? 'customer' : 'item-owner',
          name: viewerIsOwner ? 'ผู้เช่า' : 'ผู้ปล่อยเช่า',
          role: viewerIsOwner
              ? ChatParticipantRole.renter
              : ChatParticipantRole.owner,
          avatarAsset: '',
          preview: '',
          timeLabel: '',
          itemId: 1,
        );
        final stream = StreamController<List<ChatMessage>>();
        addTearDown(stream.close);
        final availabilityChanges = StreamController<void>.broadcast();
        addTearDown(availabilityChanges.close);
        final messages = _MockStreamMessages();
        when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
        final bloc = ChatDetailBloc(
          streamMessages: messages,
          sendMessage: _MockSendMessage(),
        );
        addTearDown(bloc.close);
        final queue = _MockRentalQueue();
        var occupied = false;
        final initialAvailability = Completer<Set<int>>();
        when(() => queue.listItems(conversation.id)).thenAnswer(
          (_) async =>
              occupied && !viewerIsOwner ? [(id: 1, name: 'โต๊ะ')] : [],
        );
        final completed = BookingRequestData(
          item: BookingItemInfo.defaultMockItem.copyWith(
            id: 1,
            title: 'โต๊ะ',
            imageUrl: '',
          ),
          startDate: DateTime(2026, 11, 26),
          endDate: DateTime(2026, 11, 27),
          startTime: const TimeOfDay(hour: 9, minute: 0),
          endTime: const TimeOfDay(hour: 9, minute: 0),
          location: 'จุดนัดรับ',
          bookingId: 25,
          status: 'completed',
          isCustomerRequest: true,
        );
        ChatMessage message(int index, String content) => ChatMessage(
          id: '$index',
          conversationId: conversation.id,
          senderId: 'customer',
          message: content,
          createdAt: DateTime(2026, 11, 27, 10, index),
          isMine: !viewerIsOwner,
        );
        const inquiry = ItemInquiryData(itemId: 1, itemName: 'โต๊ะ');
        final history = [
          message(1, completed.toChatMessagePayload()),
          message(2, inquiry.toChatMessagePayload()),
          message(
            3,
            const ItemInquiryData(
              itemId: 2,
              itemName: 'กล้อง',
            ).toChatMessagePayload(),
          ),
        ];
        final renewed = message(
          4,
          inquiry.withPreviousBookingId(25).toChatMessagePayload(),
        );
        Finder inquiryCard(String id) => find.byWidgetPredicate(
          (widget) =>
              widget is ItemInquiryBubbleCard && widget.message.id == id,
        );
        final queueButton = find.text('ขอคิวเช่าต่อ');
        final queueNotice = find.textContaining('กรุณาต่อคิวเพื่อเช่าต่อ');
        final sendRequest = find.descendant(
          of: inquiryCard('4'),
          matching: find.text('ส่งคำขอเช่าอุปกรณ์นี้'),
        );

        await tester.pumpWidget(
          MaterialApp(
            home: ChatDetailScreen(
              conversation: conversation,
              chatDetailBloc: bloc,
              rentalQueueSource: queue,
              getUnavailableRentalItemIds: (ids) async {
                final unavailable = !initialAvailability.isCompleted
                    ? await initialAvailability.future
                    : {if (occupied) 1};
                return unavailable.intersection(ids);
              },
              watchRentalAvailabilityChanges: (id) =>
                  id == 1 ? availabilityChanges.stream : const Stream.empty(),
            ),
          ),
        );
        stream.add([...history, renewed]);
        await tester.pumpAndSettle();
        expect(find.text('การเช่าเสร็จสิ้น'), findsOneWidget);
        expect(inquiryCard('2'), findsNothing);
        expect(inquiryCard('3'), findsOneWidget);
        final wasVisibleWhileLoading = inquiryCard('4').evaluate().isNotEmpty;
        expect(sendRequest, findsNothing);

        initialAvailability.complete({});
        await tester.pumpAndSettle();
        expect(inquiryCard('4'), findsOneWidget);
        expect(sendRequest, viewerIsOwner ? findsNothing : findsOneWidget);

        occupied = true;
        availabilityChanges.add(null);
        await tester.pumpAndSettle();
        expect(inquiryCard('4'), findsOneWidget);
        expect(wasVisibleWhileLoading, isTrue);
        expect(sendRequest, findsNothing);
        expect(queueNotice, findsNothing);
        expect(queueButton, viewerIsOwner ? findsNothing : findsOneWidget);
        if (!viewerIsOwner) {
          final composer = find.byKey(const ValueKey('chat-message-field'));
          expect(
            tester.getRect(queueButton).bottom,
            lessThanOrEqualTo(tester.getRect(composer).top),
          );
        }

        occupied = false;
        availabilityChanges.add(null);
        await tester.pumpAndSettle();
        expect(inquiryCard('2'), findsNothing);
        expect(inquiryCard('4'), findsOneWidget);
        expect(sendRequest, viewerIsOwner ? findsNothing : findsOneWidget);
        expect(queueButton, findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
      },
    );
  }

  testWidgets('queue prompts follow the eligibility of each item in chat', (
    tester,
  ) async {
    const cameraImage = 'https://example.test/camera.jpg';
    const lensImage = 'https://example.test/lens.jpg';
    final cameraPhoto = Completer<String>();
    AuthSession.saveAccessToken('test-token');
    addTearDown(AuthSession.clear);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    const conversation = ChatConversation(
      id: 'queue-room',
      otherUserId: 'item-owner',
      name: 'ผู้ปล่อยเช่า',
      // ห้องเดิมอาจบันทึกบทบาทไว้คนละฝั่งกับเจ้าของประกาศปัจจุบัน
      role: ChatParticipantRole.renter,
      avatarAsset: '',
      preview: '',
      timeLabel: '',
    );
    final stream = StreamController<List<ChatMessage>>();
    addTearDown(stream.close);
    final messages = _MockStreamMessages();
    when(() => messages(conversation.id)).thenAnswer((_) => stream.stream);
    final bloc = ChatDetailBloc(
      streamMessages: messages,
      sendMessage: _MockSendMessage(),
    );
    addTearDown(bloc.close);
    final queue = _MockRentalQueue();
    var items = <({int id, String name})>[];
    when(() => queue.listItems(conversation.id)).thenAnswer((_) async => items);
    when(
      () => queue.runAction(conversation.id, 'request', itemId: 8),
    ).thenAnswer((_) async {
      items = [];
      return {'message_id': 35};
    });

    await tester.pumpWidget(
      MaterialApp(
        home: ChatDetailScreen(
          conversation: conversation,
          chatDetailBloc: bloc,
          rentalQueueSource: queue,
          getRentalQueueItemImages: (itemIds) async => {
            if (itemIds.contains(8)) 8: await cameraPhoto.future,
            if (itemIds.contains(9)) 9: lensImage,
          },
        ),
      ),
    );
    stream.add([
      ChatMessage(
        id: '34',
        conversationId: conversation.id,
        senderId: conversation.otherUserId,
        message:
            '{"rentalQueue":{"itemId":9,"name":"เลนส์","status":"invited"}}',
        createdAt: DateTime.utc(2026, 11, 27),
        isMine: false,
      ),
    ]);
    await tester.pumpAndSettle();
    final requestQueue = find.text('ขอคิวเช่าต่อ');
    final invitation = find.text('เจ้าของชวนคุณเข้าคิว');
    expect(requestQueue, findsNothing);
    expect(invitation, findsNothing);

    items = [(id: 8, name: 'กล้องที่กำลังถูกเช่า')];
    await tester.pump(const Duration(seconds: 30));
    await tester.pumpAndSettle();
    expect(invitation, findsNothing);

    items = [...items, (id: 9, name: 'เลนส์')];
    await tester.pump(const Duration(seconds: 30));
    await tester.pumpAndSettle();
    expect(invitation, findsOneWidget);
    final invitationPhoto = find.descendant(
      of: find.byType(RentalQueueCard),
      matching: find.byType(ChatCachedImage),
    );
    expect(tester.widget<ChatCachedImage>(invitationPhoto).imageUrl, lensImage);

    items = [(id: 8, name: 'กล้องที่กำลังถูกเช่า')];
    await tester.pump(const Duration(seconds: 30));
    await tester.pumpAndSettle();
    expect(invitation, findsNothing);
    final field = find.byKey(const ValueKey('chat-message-field'));
    expect(requestQueue.hitTestable(), findsOneWidget);
    expect(
      tester.getRect(requestQueue).bottom,
      lessThanOrEqualTo(tester.getRect(field).top),
    );
    await tester.tap(requestQueue);
    await tester.pumpAndSettle();
    final cameraTile = find.widgetWithText(ListTile, 'กล้องที่กำลังถูกเช่า');
    final cameraTilePhoto = find.descendant(
      of: cameraTile,
      matching: find.byType(ChatCachedImage),
    );
    expect(cameraTilePhoto, findsNothing);
    cameraPhoto.complete(cameraImage);
    await tester.pumpAndSettle();
    expect(
      tester.widget<ChatCachedImage>(cameraTilePhoto).imageUrl,
      cameraImage,
    );
    await tester.tap(find.text('กล้องที่กำลังถูกเช่า'));
    await tester.pumpAndSettle();

    verify(
      () => queue.runAction(conversation.id, 'request', itemId: 8),
    ).called(1);
    expect(requestQueue, findsNothing);

    stream.add([
      ChatMessage(
        id: '35',
        conversationId: conversation.id,
        senderId: 'customer',
        message:
            '{"rentalQueue":{"itemId":8,"name":"กล้อง",'
            '"status":"accepted","requestedByRenter":true,'
            '"acceptedAt":"2026-11-27T03:00:00Z"}}',
        createdAt: DateTime.utc(2026, 11, 27, 1),
        isMine: true,
      ),
    ]);
    await tester.pumpAndSettle();
    expect(find.text('ส่งคำขอเช่า'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
