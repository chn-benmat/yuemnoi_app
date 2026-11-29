import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/features/chat/data/datasources/chat_remote_data_source.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:supabase_flutter/supabase_flutter.dart';

void main() {
  test('reads rental availability only for the requested items', () async {
    final client = SupabaseClient(
      'https://chat.test',
      'test-key',
      httpClient: MockClient((request) async {
        expect(request.url.path, '/rest/v1/item_tb');
        expect(request.url.queryParameters, {
          'id': 'in.(1,2,3)',
          'select': 'id,is_rental_occupied,is_rental_queue_held',
        });
        return http.Response(
          '['
          '{"id":1,"is_rental_occupied":true,"is_rental_queue_held":false},'
          '{"id":2,"is_rental_occupied":false,"is_rental_queue_held":true},'
          '{"id":3,"is_rental_occupied":false,"is_rental_queue_held":false}'
          ']',
          200,
          headers: {'content-type': 'application/json'},
          request: request,
        );
      }),
    );
    addTearDown(client.dispose);

    final source = ChatRemoteDataSource(client: client);
    expect(await source.getUnavailableRentalItemIds({1, 2, 3}), {1, 2});
  });

  test('reads the first available photo for each requested queue item', () async {
    final client = SupabaseClient(
      'https://chat.test',
      'test-key',
      httpClient: MockClient((request) async {
        expect(request.url.path, '/rest/v1/item_tb');
        expect(request.url.queryParameters, {
          'id': 'in.(1,2,3)',
          'select': 'id,item_image_url',
        });
        return http.Response(
          '['
          '{"id":1,"item_image_url":[" ","https://chat.test/camera.jpg","https://chat.test/side.jpg"]},'
          '{"id":2,"item_image_url":"https://chat.test/lens.jpg"},'
          '{"id":3,"item_image_url":[]}'
          ']',
          200,
          headers: {'content-type': 'application/json'},
          request: request,
        );
      }),
    );
    addTearDown(client.dispose);

    final source = ChatRemoteDataSource(client: client);
    expect(await source.getRentalQueueItemImages({1, 2, 3}), {
      1: 'https://chat.test/camera.jpg',
      2: 'https://chat.test/lens.jpg',
    });
  });
}
