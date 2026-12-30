"""Coverage for CustomLimitOffsetPagination defaults.

The paginator uses ``limit`` and ``offset``, defaults to 20 rows, and
returns the page payload without count/next/previous metadata.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.pagination import CustomLimitOffsetPagination


class CustomLimitOffsetPaginationTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.paginator = CustomLimitOffsetPagination()
        self.items = list(range(25))

    def paginate(self, query=""):
        request = Request(self.factory.get(f"/items/{query}"))
        return self.paginator.paginate_queryset(self.items, request)

    def test_default_limit_is_twenty(self):
        page = self.paginate()
        self.assertEqual(page, list(range(20)))

    def test_limit_and_offset_select_a_window(self):
        page = self.paginate("?limit=5&offset=20")
        self.assertEqual(page, [20, 21, 22, 23, 24])

    def test_paginated_response_returns_only_the_page_data(self):
        page = self.paginate("?limit=2")
        response = self.paginator.get_paginated_response(page)
        self.assertEqual(response.data, [0, 1])
        self.assertNotIsInstance(response.data, dict)
