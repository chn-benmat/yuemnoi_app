import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/core/models/pickup_location.dart';
import 'package:frontend/core/network/api_client.dart';
import 'package:frontend/core/network/auth_session.dart';
import 'package:frontend/core/services/favorite_service.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:frontend/features/item_detail/data/datasources/item_complaint_remote_data_source.dart';
import 'package:frontend/features/item_detail/data/models/item_detail_model.dart';
import 'package:frontend/features/item_detail/domain/entities/item_detail.dart';
import 'package:frontend/features/item_detail/domain/repositories/item_detail_repository.dart';
import 'package:frontend/features/item_detail/domain/usecases/get_item_detail_usecase.dart';
import 'package:frontend/features/item_detail/domain/usecases/update_item_usecase.dart';
import 'package:frontend/features/item_detail/presentation/bloc/item_detail_bloc.dart';
import 'package:frontend/features/item_detail/presentation/pages/item_detail.dart';
import 'package:mocktail/mocktail.dart';

class _MockItemDetailRepository extends Mock implements ItemDetailRepository {}

class _MockComplaintApi extends Mock implements ApiClient {}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await FavoriteService.instance.init();
  });
  ItemDetail item({
    required bool isOwner,
    List<String> imageUrls = const [],
    String description = 'อุปกรณ์ถ่ายภาพสำหรับงานทุกประเภท',
    String status = 'verified',
    bool ownerVerified = false,
    List<ItemReview> reviews = const [],
    bool longContent = false,
    bool dualPricing = false,
  }) => ItemDetail(
    id: 7,
    owner: ItemOwner(
      userId: 'owner-id',
      displayName: 'Jessica',
      imageUrl: '',
      isVerified: ownerVerified,
    ),
    name: longContent
        ? 'ชุดกล้องพร้อมเลนส์สำหรับถ่ายภาพและวิดีโอในทุกโอกาส'
        : 'ชุดรวมเลนส์รวม',
    imageUrls: imageUrls,
    description: description,
    category: 'กล้องและอุปกรณ์ถ่ายภาพ',
    price: dualPricing ? 75 : (longContent ? 1250000 : 1000),
    additionalDailyPrice: dualPricing ? 410 : null,
    status: status,
    rentalType: dualPricing ? 'รายชั่วโมง' : 'รายวัน',
    reviews: reviews,
    isOwner: isOwner,
    pickupLocation: longContent
        ? const PickupLocation(
            name: 'หน้ามหาวิทยาลัยบริเวณประตูทางเข้าฝั่งสถานีรถไฟฟ้า',
            address: 'กรุงเทพมหานคร',
            latitude: 13.75,
            longitude: 100.5,
          )
        : null,
  );

  Future<void> pumpDetail(
    WidgetTester tester, {
    required bool isOwner,
    List<String> imageUrls = const [],
    String description = 'อุปกรณ์ถ่ายภาพสำหรับงานทุกประเภท',
    String status = 'verified',
    bool ownerVerified = false,
    List<ItemReview> reviews = const [],
    bool longContent = false,
    double textScale = 1,
    bool preview = false,
    bool dualPricing = false,
    ApiClient? complaintApi,
    String contactPhone = '',
  }) async {
    final repository = _MockItemDetailRepository();
    final detail = item(
      isOwner: isOwner,
      imageUrls: imageUrls,
      description: description,
      status: status,
      ownerVerified: ownerVerified,
      longContent: longContent,
      dualPricing: dualPricing,
      reviews: reviews,
    );
    final bloc = ItemDetailBloc(
      getItem: GetItemDetailUseCase(repository),
      updateItem: UpdateItemUseCase(repository),
      initialItem: detail,
    );
    addTearDown(bloc.close);
    await tester.pumpWidget(
      MaterialApp(
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: BlocProvider.value(
          value: bloc,
          child: ItemDetailScreen(
            itemId: 7,
            preview: preview,
            previewItem: preview ? detail : null,
            complaintDataSource: ItemComplaintRemoteDataSource(
              apiClient: complaintApi,
            ),
            loadContactPhone: () async => contactPhone,
          ),
        ),
      ),
    );
    await tester.pump();
  }

  for (final preview in [false, true]) {
    testWidgets(
      '${preview ? 'owner preview' : 'renter detail'} has a white header and dark status icons',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(390, 844);
        tester.view.padding = const FakeViewPadding(top: 32, bottom: 24);
        addTearDown(tester.view.reset);

        await pumpDetail(tester, isOwner: preview, preview: preview);

        final layer =
            tester.binding.renderViews.single.debugLayer! as OffsetLayer;
        final overlay = layer.find<SystemUiOverlayStyle>(const Offset(195, 16));
        final headerColors = await tester.runAsync(() async {
          final image = await layer.toImage(
            const Rect.fromLTWH(0, 0, 390, 100),
          );
          final pixels = (await image.toByteData())!;
          image.dispose();
          return [
            for (final y in [16, 56]) pixels.getUint32((y * 390 + 195) * 4),
          ];
        });

        expect(headerColors, [0xFFFFFFFF, 0xFFFFFFFF]);
        expect(overlay?.statusBarIconBrightness, Brightness.dark);
        expect(overlay?.statusBarBrightness, Brightness.light);
      },
    );
  }

  testWidgets('shows occupied status on item details', (tester) async {
    final repository = _MockItemDetailRepository();
    final bloc = ItemDetailBloc(
      getItem: GetItemDetailUseCase(repository),
      updateItem: UpdateItemUseCase(repository),
      initialItem: ItemDetailModel.fromApiResponse(
        item: const {
          'id': 7,
          'user_id': 'owner-id',
          'is_rental_occupied': true,
        },
        currentUserId: 'renter-id',
      ),
    );
    addTearDown(bloc.close);
    await tester.pumpWidget(
      MaterialApp(
        home: BlocProvider.value(
          value: bloc,
          child: const ItemDetailScreen(itemId: 7),
        ),
      ),
    );
    expect(find.text('กำลังถูกเช่า'), findsOneWidget);
    expect(find.text('แชทสอบถาม'), findsOneWidget);
  });

  testWidgets('shows hourly and daily rental prices on the item detail', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await pumpDetail(tester, isOwner: false, dualPricing: true, textScale: 1.3);
    expect(find.text('ต่อชั่วโมง').hitTestable(), findsOneWidget);
    expect(find.text('฿75').hitTestable(), findsOneWidget);
    expect(find.text('ต่อวัน').hitTestable(), findsOneWidget);
    expect(find.text('฿410').hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
    expect(tester.takeException(), isNull);
  });

  testWidgets('review content stays readable at narrow width and large text', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    const message = 'Great condition and easy pickup. Would rent again!';
    await pumpDetail(
      tester,
      isOwner: false,
      textScale: 1.3,
      reviews: const [
        ItemReview(
          id: 1,
          reviewer: ItemOwner(
            userId: 'renter',
            displayName: 'A very long reviewer display name',
            imageUrl: '',
          ),
          rating: 4.5,
          description: message,
        ),
      ],
    );
    await tester.ensureVisible(find.text(message));
    await tester.pumpAndSettle();
    expect(find.text('4.5/5'), findsOneWidget);
    final text = tester.widget<Text>(find.text(message));
    expect(text.style?.fontStyle, isNot(FontStyle.italic));
    expect(text.maxLines, isNull);
    expect(find.text('ดูเพิ่มเติม'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('shows two review previews with a button below to open all', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(375, 600);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final reviews = List.generate(
      6,
      (index) => ItemReview(
        id: index,
        reviewer: ItemOwner(
          userId: 'r$index',
          displayName: 'Renter $index',
          imageUrl: '',
        ),
        rating: index == 5 ? 1 : 5,
        description: 'Review number $index',
      ),
    );
    await pumpDetail(tester, isOwner: false, reviews: reviews);
    expect(find.text('คะแนนเฉลี่ย 4.3/5'), findsOneWidget);
    expect(find.text('Review number 0'), findsOneWidget);
    final secondReview = find.text('Review number 1');
    expect(secondReview, findsOneWidget);
    expect(find.text('Review number 2'), findsNothing);

    final more = find.widgetWithText(TextButton, 'ดูเพิ่มเติม');
    await Scrollable.ensureVisible(tester.element(more), alignment: 0.25);
    await tester.pumpAndSettle();
    expect(
      tester.getTopLeft(more).dy,
      greaterThan(tester.getBottomLeft(secondReview).dy),
    );
    await tester.tap(more);
    await tester.pumpAndSettle();
    expect(find.text('รีวิวทั้งหมด'), findsOneWidget);
    final list = find.byType(ListView);
    await tester.scrollUntilVisible(
      find.text('Review number 5'),
      300,
      scrollable: find.descendant(of: list, matching: find.byType(Scrollable)),
    );
    expect(find.text('Review number 5'), findsOneWidget);
    await tester.ensureVisible(find.text('1 ดาว'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('1 ดาว'));
    await tester.pumpAndSettle();
    expect(find.text('1 รีวิว'), findsOneWidget);
    expect(find.text('Review number 0'), findsNothing);
    expect(find.text('Review number 5'), findsOneWidget);
    await tester.ensureVisible(find.text('2 ดาว'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('2 ดาว'));
    await tester.pumpAndSettle();
    expect(find.text('ยังไม่มีรีวิวในระดับดาวนี้'), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });

  testWidgets('shows option A management sections for the owner', (
    tester,
  ) async {
    await pumpDetail(tester, isOwner: true);

    expect(find.text('รายละเอียดอุปกรณ์'), findsOneWidget);
    expect(find.text('ดูรายละเอียด'), findsNothing);
    expect(find.text('การแสดงผล'), findsOneWidget);
    expect(find.text('แก้ไขอุปกรณ์'), findsOneWidget);
    expect(find.text('ข้อความตอบกลับอัตโนมัติ'), findsOneWidget);
    expect(find.text('ตั้งค่าการเช่า'), findsNothing);
    expect(find.text('รูปภาพ'), findsNothing);
    expect(find.text('ลบอุปกรณ์'), findsOneWidget);
    expect(find.text('แชทสอบถาม'), findsNothing);
  });

  testWidgets(
    'owner can preview the renter view without chatting with themselves',
    (tester) async {
      await pumpDetail(tester, isOwner: true, preview: true);
      expect(find.text('แชทสอบถาม'), findsOneWidget);
      expect(find.text('การแสดงผล'), findsNothing);
      expect(find.text('แก้ไขอุปกรณ์'), findsNothing);
      final button = tester.widget<FilledButton>(
        find.ancestor(
          of: find.text('แชทสอบถาม'),
          matching: find.byType(FilledButton),
        ),
      );
      expect(button.onPressed, isNull);
    },
  );

  testWidgets('owner management does not show a rental status badge', (
    tester,
  ) async {
    await pumpDetail(tester, isOwner: true, status: 'available');
    expect(find.text('เปิดให้เช่า'), findsNothing);
    expect(find.text('พร้อมให้เช่า'), findsNothing);
    expect(find.text('ดูรายละเอียด'), findsNothing);
  });

  testWidgets('shows chat action when the signed-in user is not the owner', (
    tester,
  ) async {
    await pumpDetail(tester, isOwner: false);

    expect(find.text('แชทสอบถาม'), findsOneWidget);
    expect(find.text('฿1,000'), findsOneWidget);
    expect(find.text('แก้ไขอุปกรณ์ของคุณ'), findsNothing);
    expect(find.text('การแสดงผล'), findsNothing);
    expect(find.text('ลบอุปกรณ์'), findsNothing);
  });

  for (final isOwner in [false, true]) {
    testWidgets(
      '${isOwner ? 'owner' : 'renter'} sees the pickup location without opening another app',
      (tester) async {
        final launches = <MethodCall>[];
        const channel = MethodChannel('plugins.flutter.io/url_launcher');
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          channel,
          (call) async {
            launches.add(call);
            return true;
          },
        );
        addTearDown(
          () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
            channel,
            null,
          ),
        );
        await pumpDetail(tester, isOwner: isOwner, longContent: true);

        final location = find.text(
          'หน้ามหาวิทยาลัยบริเวณประตูทางเข้าฝั่งสถานีรถไฟฟ้า',
        );
        await tester.ensureVisible(location);
        await tester.pumpAndSettle();
        await tester.tap(location);
        await tester.pumpAndSettle();

        expect(location, findsOneWidget);
        expect(launches, isEmpty);
        expect(
          Navigator.of(tester.element(find.byType(ItemDetailScreen))).canPop(),
          isFalse,
        );
      },
    );
  }

  testWidgets('asks for a contact phone before opening a rental chat', (
    tester,
  ) async {
    AuthSession.saveAccessToken('test-access-token');
    addTearDown(AuthSession.clear);
    await pumpDetail(tester, isOwner: false);

    await tester.tap(find.text('แชทสอบถาม'));
    await tester.pumpAndSettle();

    expect(find.text('เพิ่มเบอร์โทรศัพท์'), findsOneWidget);
    expect(find.text('กรุณาใส่เบอร์โทรศัพท์สำหรับการติดต่อ'), findsOneWidget);
    expect(find.text('ยกเลิก'), findsOneWidget);
    expect(find.text('เพิ่มเบอร์โทร'), findsOneWidget);
  });

  testWidgets('a saved profile phone opens the rental chat without asking', (
    tester,
  ) async {
    AuthSession.saveAccessToken('test-access-token');
    addTearDown(AuthSession.clear);
    await pumpDetail(tester, isOwner: false, contactPhone: '0812345678');

    await tester.tap(find.text('แชทสอบถาม'));
    await tester.pumpAndSettle();

    expect(find.text('กรุณาใส่เบอร์โทรศัพท์สำหรับการติดต่อ'), findsNothing);
  });

  testWidgets(
    'renders top floating action buttons and reports from the overflow menu',
    (tester) async {
      await pumpDetail(tester, isOwner: false);

      expect(find.byIcon(Icons.arrow_back_rounded), findsOneWidget);
      expect(find.byIcon(Icons.share_outlined), findsOneWidget);
      expect(find.byIcon(Icons.favorite_border_rounded), findsOneWidget);
      expect(find.byIcon(Icons.more_horiz_rounded), findsOneWidget);
      expect(find.byIcon(Icons.flag_outlined), findsNothing);

      // Tap favorite to toggle state
      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      expect(find.byIcon(Icons.favorite_rounded), findsOneWidget);
      expect(find.byType(SnackBar), findsNothing);
      expect(find.byType(AlertDialog), findsNothing);

      // รายงานปัญหาอยู่ในเมนูเพิ่มเติม เพื่อให้ส่วนรูปสินค้าโปร่งขึ้น
      await tester.tap(find.byTooltip('เพิ่มเติม'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('รายงานปัญหา'));
      await tester.pumpAndSettle();

      expect(find.text('รายงานปัญหาอุปกรณ์นี้'), findsOneWidget);
      expect(find.text('เนื้อหาไม่เหมาะสม / หลอกลวง'), findsOneWidget);
      await tester.tap(find.text('เนื้อหาไม่เหมาะสม / หลอกลวง'));
      await tester.pumpAndSettle();
      expect(find.text('เข้าสู่ระบบเพื่อรายงานปัญหา'), findsOneWidget);
      expect(
        find.text('ส่งรายงานปัญหาให้ทีมงานตรวจสอบเรียบร้อยแล้ว'),
        findsNothing,
      );
    },
  );

  testWidgets('renders image counter badge when item has images', (
    tester,
  ) async {
    await pumpDetail(
      tester,
      isOwner: false,
      imageUrls: ['https://example.com/1.jpg', 'https://example.com/2.jpg'],
    );

    expect(find.text('1/2'), findsOneWidget);
  });

  testWidgets('shows why a short equipment report cannot be submitted', (
    tester,
  ) async {
    AuthSession.saveAccessToken('test-access-token');
    addTearDown(AuthSession.clear);
    await pumpDetail(tester, isOwner: false);

    await tester.tap(find.byTooltip('เพิ่มเติม'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('รายงานปัญหา'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('ราคาหรือข้อมูลอุปกรณ์ไม่ถูกต้อง'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '  สั้น  ');
    await tester.tap(find.text('ส่งรายงาน'));
    await tester.pumpAndSettle();

    expect(
      find.text('กรุณาระบุรายละเอียดอย่างน้อย 5 ตัวอักษร'),
      findsOneWidget,
    );
    expect(find.byType(AlertDialog), findsOneWidget);
  });

  testWidgets(
    'reports damaged equipment and keeps details after a failed send',
    (tester) async {
      AuthSession.saveAccessToken('test-access-token');
      addTearDown(AuthSession.clear);
      final api = _MockComplaintApi();
      final firstResponse = Completer<ApiResponse>();
      const reason = 'อุปกรณ์ชำรุดหรือใช้งานไม่ได้';
      const details = 'อุปกรณ์เปิดเครื่องไม่ได้';
      const payload = {
        'item_id': 7,
        'description':
            'เหตุผล: อุปกรณ์ชำรุดหรือใช้งานไม่ได้\nอุปกรณ์เปิดเครื่องไม่ได้',
      };
      const headers = {'Authorization': 'Bearer test-access-token'};
      when(
        () => api.post('/api/complaints', data: payload, headers: headers),
      ).thenAnswer((_) => firstResponse.future);
      await pumpDetail(tester, isOwner: false, complaintApi: api);

      await tester.tap(find.byTooltip('เพิ่มเติม'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('รายงานปัญหา'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text(reason));
      await tester.tap(find.text(reason));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '  $details  ');
      await tester.tap(find.text('ส่งรายงาน'));
      await tester.pumpAndSettle();

      final sending = tester.widget<FilledButton>(
        find.widgetWithText(FilledButton, 'กำลังส่งรายงาน…'),
      );
      expect(sending.onPressed, isNull);
      verify(
        () => api.post('/api/complaints', data: payload, headers: headers),
      ).called(1);
      const success = 'ส่งรายงานปัญหาให้ทีมงานตรวจสอบเรียบร้อยแล้ว';
      expect(find.text(success), findsNothing);

      firstResponse.complete(
        const ApiResponse(statusCode: 200, data: <String, dynamic>{}),
      );
      await tester.pumpAndSettle();
      expect(find.text('ส่งรายงานไม่สำเร็จ กรุณาลองใหม่'), findsOneWidget);
      expect(
        tester.widget<TextField>(find.byType(TextField)).controller!.text,
        '  $details  ',
      );
      expect(find.text(success), findsNothing);

      when(
        () => api.post('/api/complaints', data: payload, headers: headers),
      ).thenAnswer(
        (_) async => const ApiResponse(
          statusCode: 200,
          data: {
            'id': 'a9f0eebc-d686-4d5b-9cef-d918672a75a7',
            'status': 'open',
          },
        ),
      );
      await tester.tap(find.text('ส่งรายงาน'));
      await tester.pumpAndSettle();

      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text(success), findsOneWidget);
      verify(
        () => api.post('/api/complaints', data: payload, headers: headers),
      ).called(1);
    },
  );

  testWidgets('long descriptions expand while the chat action stays fixed', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(375, 812);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final description = List.filled(
      12,
      'รายละเอียดเลนส์และอุปกรณ์ที่ให้เช่า',
    ).join('\n');
    await pumpDetail(tester, isOwner: false, description: description);
    await tester.ensureVisible(find.text('อ่านเพิ่มเติม'));
    await tester.pumpAndSettle();
    final chatPosition = tester.getCenter(find.text('แชทสอบถาม'));
    final collapsedHeight = tester.getSize(find.text(description)).height;

    await tester.tap(find.text('อ่านเพิ่มเติม'));
    await tester.pump();

    expect(
      tester.getSize(find.text(description)).height,
      greaterThan(collapsedHeight),
    );
    expect(tester.getCenter(find.text('แชทสอบถาม')), chatPosition);
    await tester.ensureVisible(find.text('ย่อรายละเอียด'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('ย่อรายละเอียด'));
    await tester.pump();
    expect(tester.getSize(find.text(description)).height, collapsedHeight);
    expect(tester.takeException(), isNull);
  });

  testWidgets('verification and rental readiness follow actual item data', (
    tester,
  ) async {
    await pumpDetail(tester, isOwner: false);
    expect(find.text('พร้อมให้เช่า'), findsNothing);
    expect(find.text('ยืนยันตัวตนแล้ว'), findsNothing);

    await pumpDetail(
      tester,
      isOwner: false,
      ownerVerified: true,
      status: 'available',
    );
    expect(find.text('พร้อมให้เช่า'), findsNothing);
    expect(find.text('ยืนยันตัวตนแล้ว'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  for (final width in [320.0, 375.0, 414.0, 768.0]) {
    testWidgets('keeps rental price and chat usable at ${width.toInt()}px', (
      tester,
    ) async {
      tester.view.physicalSize = Size(width, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await pumpDetail(
        tester,
        isOwner: false,
        status: 'available',
        ownerVerified: true,
        longContent: true,
        textScale: 1.3,
      );
      final chat = find.text('แชทสอบถาม');
      final chatPosition = tester.getCenter(chat);
      expect(chatPosition.dx, inExclusiveRange(0, width));
      expect(chatPosition.dy, inExclusiveRange(0, 900));
      await tester.drag(
        find.byKey(const ValueKey('item-detail-scroll')),
        const Offset(0, -650),
      );
      await tester.pumpAndSettle();
      expect(tester.getCenter(chat), chatPosition);
      expect(
        find
            .descendant(
              of: find.byKey(const ValueKey('item-chat-action-bar')),
              matching: find.text('฿1,250,000'),
            )
            .hitTestable(),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });
  }
}
