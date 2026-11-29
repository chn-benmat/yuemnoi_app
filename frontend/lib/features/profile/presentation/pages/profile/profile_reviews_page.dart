import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../../../../core/constants/colors.dart';
import '../../../../item_detail/presentation/widgets/review_content.dart';
import '../../../domain/entities/profile_storefront.dart';

// ใช้โทนสีชุดเดียวกับหน้ารีวิวทั้งหมดของอุปกรณ์ เพื่อให้สองหน้าดูเป็นระบบเดียวกัน
abstract final class _ReviewStyle {
  static const accent = AppColors.primaryColor;
  static const surface = Colors.white;
  static const accentSurface = Color(0xFFF0E5FC);
  static const ink = Color(0xFF241B32);
  static const secondary = Color(0xFF746B80);
  static const rule = Color(0xFFEDE7F3);
}

class ProfileReviewsPage extends StatefulWidget {
  const ProfileReviewsPage({super.key, required this.storefront});

  final ProfileStorefront storefront;

  @override
  State<ProfileReviewsPage> createState() => _ProfileReviewsPageState();
}

class _ProfileReviewsPageState extends State<ProfileReviewsPage> {
  int? _stars;

  @override
  Widget build(BuildContext context) {
    final itemNames = {
      for (final entry in widget.storefront.items)
        entry.item.id: entry.item.title,
    };
    final reviews =
        widget.storefront.reviewDetails
            .where(
              (review) => _stars == null || review.rating.round() == _stars,
            )
            .toList()
          ..sort(
            (a, b) => (b.createdAt ?? DateTime(0)).compareTo(
              a.createdAt ?? DateTime(0),
            ),
          );
    return Scaffold(
      backgroundColor: _ReviewStyle.surface,
      appBar: AppBar(title: const Text('รีวิวทั้งหมด')),
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 8),
              child: Row(
                children: [
                  for (final stars in <int?>[null, 5, 4, 3, 2, 1])
                    Padding(
                      padding: const EdgeInsets.only(right: 8),
                      child: ChoiceChip(
                        label: Text(stars == null ? 'ทั้งหมด' : '$stars ดาว'),
                        selected: _stars == stars,
                        onSelected: (_) => setState(() => _stars = stars),
                      ),
                    ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
              child: Text(
                '${reviews.length} รีวิว',
                style: const TextStyle(color: _ReviewStyle.secondary),
              ),
            ),
            Expanded(
              child: reviews.isEmpty
                  ? Center(
                      child: Text(
                        _stars == null
                            ? 'ยังไม่มีรีวิว'
                            : 'ยังไม่มีรีวิวในระดับดาวนี้',
                      ),
                    )
                  : ListView.separated(
                      padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
                      itemCount: reviews.length,
                      separatorBuilder: (_, _) => const SizedBox(height: 12),
                      itemBuilder: (_, index) => _ReviewCard(
                        review: reviews[index],
                        itemName: itemNames[reviews[index].itemId],
                      ),
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ReviewCard extends StatelessWidget {
  const _ReviewCard({required this.review, this.itemName});

  final StorefrontReview review;
  final String? itemName;

  @override
  Widget build(BuildContext context) {
    final createdAt = review.createdAt;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: _ReviewStyle.surface,
        border: Border.all(color: _ReviewStyle.rule),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              _Avatar(imageUrl: review.avatarUrl ?? '', size: 40),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  review.reviewerName.isEmpty ? 'ผู้ใช้' : review.reviewerName,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: _ReviewStyle.ink,
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (createdAt != null)
                Text(
                  DateFormat('dd/MM/yyyy').format(createdAt.toLocal()),
                  style: const TextStyle(
                    color: _ReviewStyle.secondary,
                    fontSize: 12,
                  ),
                ),
            ],
          ),
          const SizedBox(height: 10),
          Semantics(
            label: 'ให้คะแนน ${review.rating.toStringAsFixed(1)} จาก 5 ดาว',
            excludeSemantics: true,
            child: Wrap(
              spacing: 8,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                _Stars(rating: review.rating),
                Text(
                  '${review.rating.toStringAsFixed(1)}/5',
                  style: const TextStyle(
                    color: _ReviewStyle.secondary,
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
          if (review.description.trim().isNotEmpty) ...[
            const SizedBox(height: 14),
            ReviewContent(description: review.description),
          ],
          // รีวิวของเจ้าของมาจากหลายอุปกรณ์ จึงบอกว่ารีวิวนี้เป็นของชิ้นไหน
          if (itemName case final String name) ...[
            const SizedBox(height: 12),
            Text(
              'อุปกรณ์: $name',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: _ReviewStyle.secondary,
                fontSize: 12,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _Stars extends StatelessWidget {
  const _Stars({required this.rating});

  final double rating;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: List.generate(
        5,
        (index) => Icon(
          index < rating.round()
              ? Icons.star_rounded
              : Icons.star_border_rounded,
          color: _ReviewStyle.accent,
          size: 16,
        ),
      ),
    );
  }
}

class _Avatar extends StatelessWidget {
  const _Avatar({required this.imageUrl, required this.size});

  final String imageUrl;
  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      padding: const EdgeInsets.all(1),
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        border: Border.all(color: _ReviewStyle.accentSurface),
      ),
      child: ClipOval(
        child: imageUrl.isEmpty
            ? Image.asset('assets/images/user.png', fit: BoxFit.cover)
            : CachedNetworkImage(
                imageUrl: imageUrl,
                fit: BoxFit.cover,
                errorWidget: (context, url, error) =>
                    Image.asset('assets/images/user.png', fit: BoxFit.cover),
              ),
      ),
    );
  }
}
