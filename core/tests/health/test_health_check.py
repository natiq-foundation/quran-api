"""Coverage for GET /health/.

The endpoint is public. Non-staff callers receive only the overall status.
Staff callers also receive per-service details for the database, S3, and
RabbitMQ.

``health_check`` counts four services when deciding the overall status, but
it only probes those three. When database, S3, and RabbitMQ are all
healthy, the response is currently ``degraded`` instead of ``healthy``.

External S3 and RabbitMQ checks are mocked. Failures are left failing.
Nothing here is skipped or marked xfail, and these tests do not change
the application code.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

User = get_user_model()


class FakeRabbit:
    def close(self):
        return None


def create_user(username, *, is_staff=False):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=f"{username}-password",
        display_name=username,
        is_staff=is_staff,
    )


HEALTHY_SETTINGS = {
    "ALLOWED_HOSTS": ["*"],
    "AWS_ACCESS_KEY_ID": "key",
    "AWS_SECRET_ACCESS_KEY": "secret",
    "AWS_STORAGE_BUCKET_NAME": "bucket",
    "AWS_S3_ENDPOINT_URL": "http://s3.example",
    "CELERY_BROKER_URL": "amqp://guest:guest@localhost:5672//",
}


@override_settings(ALLOWED_HOSTS=["*"])
class HealthCheckTests(APITestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        self.user = create_user("health-user")
        self.staff = create_user("health-staff", is_staff=True)

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"health {action} returned {response.status_code}: {response.content[:1200]!r}",
        )

    def test_anonymous_health_check_hides_service_details(self):
        response = self.client.get("/health/")
        self.assertIn(
            response.status_code,
            (status.HTTP_200_OK, status.HTTP_503_SERVICE_UNAVAILABLE),
            response.content,
        )
        self.assertIn(response.data["status"], ("healthy", "degraded", "unhealthy"))
        self.assertNotIn("services", response.data)

    def test_authenticated_non_staff_health_check_hides_service_details(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get("/health/")
        self.assertIn(
            response.status_code,
            (status.HTTP_200_OK, status.HTTP_503_SERVICE_UNAVAILABLE),
            response.content,
        )
        self.assertNotIn("services", response.data)

    def test_staff_health_check_includes_service_details(self):
        self.client.force_authenticate(user=self.staff)
        response = self.client.get("/health/")
        self.assertIn(
            response.status_code,
            (status.HTTP_200_OK, status.HTTP_503_SERVICE_UNAVAILABLE),
            response.content,
        )
        self.assertIn("services", response.data)
        self.assertEqual(
            set(response.data["services"]),
            {"database", "s3", "rabbitmq"},
        )
        self.assertEqual(response.data["services"]["database"]["status"], "healthy")
        self.assertEqual(
            response.data["services"]["database"]["details"],
            "Database connection successful",
        )

    def test_health_post_is_not_allowed(self):
        response = self.client.post("/health/")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "POST")

    def test_missing_aws_credentials_mark_s3_unhealthy_for_staff(self):
        self.client.force_authenticate(user=self.staff)
        with override_settings(AWS_ACCESS_KEY_ID="", AWS_SECRET_ACCESS_KEY=""):
            response = self.client.get("/health/")
        self.assert_status(response, status.HTTP_200_OK, "missing aws")
        self.assertEqual(response.data["status"], "degraded")
        self.assertEqual(response.data["services"]["s3"]["status"], "unhealthy")
        self.assertEqual(
            response.data["services"]["s3"]["details"],
            "AWS credentials not configured",
        )

    @override_settings(**HEALTHY_SETTINGS)
    def test_staff_sees_healthy_s3_and_rabbitmq_when_those_checks_succeed(self):
        self.client.force_authenticate(user=self.staff)
        with patch("core.views.boto3.client") as boto_client, patch(
            "core.views.pika.BlockingConnection",
            return_value=FakeRabbit(),
        ):
            boto_client.return_value.list_objects_v2.return_value = {}
            response = self.client.get("/health/")
        self.assert_status(response, status.HTTP_200_OK, "mocked services")
        self.assertEqual(response.data["services"]["database"]["status"], "healthy")
        self.assertEqual(response.data["services"]["s3"]["status"], "healthy")
        self.assertEqual(response.data["services"]["rabbitmq"]["status"], "healthy")
        boto_client.return_value.list_objects_v2.assert_called_once()

    @override_settings(**HEALTHY_SETTINGS)
    def test_rabbitmq_failure_marks_that_service_unhealthy(self):
        self.client.force_authenticate(user=self.staff)
        with patch("core.views.boto3.client") as boto_client, patch(
            "core.views.pika.BlockingConnection",
            side_effect=Exception("mq down"),
        ):
            boto_client.return_value.list_objects_v2.return_value = {}
            response = self.client.get("/health/")
        self.assert_status(response, status.HTTP_200_OK, "rabbitmq down")
        self.assertEqual(response.data["status"], "degraded")
        self.assertEqual(response.data["services"]["rabbitmq"]["status"], "unhealthy")
        self.assertEqual(response.data["services"]["rabbitmq"]["details"], "mq down")
        self.assertEqual(response.data["services"]["s3"]["status"], "healthy")

    @override_settings(**HEALTHY_SETTINGS)
    def test_s3_failure_marks_that_service_unhealthy(self):
        self.client.force_authenticate(user=self.staff)
        with patch("core.views.boto3.client") as boto_client, patch(
            "core.views.pika.BlockingConnection",
            return_value=FakeRabbit(),
        ):
            boto_client.return_value.list_objects_v2.side_effect = Exception("s3 down")
            response = self.client.get("/health/")
        self.assert_status(response, status.HTTP_200_OK, "s3 down")
        self.assertEqual(response.data["status"], "degraded")
        self.assertEqual(response.data["services"]["s3"]["status"], "unhealthy")
        self.assertEqual(response.data["services"]["s3"]["details"], "s3 down")
        self.assertEqual(response.data["services"]["rabbitmq"]["status"], "healthy")

    @override_settings(**HEALTHY_SETTINGS)
    def test_all_probed_services_healthy_reports_healthy(self):
        self.client.force_authenticate(user=self.staff)
        with patch("core.views.boto3.client") as boto_client, patch(
            "core.views.pika.BlockingConnection",
            return_value=FakeRabbit(),
        ):
            boto_client.return_value.list_objects_v2.return_value = {}
            response = self.client.get("/health/")
            self.assert_status(response, status.HTTP_200_OK, "all healthy")
            self.assertEqual(response.data["services"]["database"]["status"], "healthy")
            self.assertEqual(response.data["services"]["s3"]["status"], "healthy")
            self.assertEqual(response.data["services"]["rabbitmq"]["status"], "healthy")
            self.assertEqual(response.data["status"], "healthy")

            self.client.force_authenticate(user=None)
            public = self.client.get("/health/")
            self.assert_status(public, status.HTTP_200_OK, "public all healthy")
            self.assertEqual(public.data, {"status": "healthy"})

    @override_settings(
        ALLOWED_HOSTS=["*"],
        AWS_ACCESS_KEY_ID="",
        AWS_SECRET_ACCESS_KEY="",
        CELERY_BROKER_URL="",
    )
    def test_all_services_unhealthy_returns_503(self):
        self.client.force_authenticate(user=self.staff)
        with patch("core.views.connection") as connection:
            connection.cursor.side_effect = Exception("db down")
            response = self.client.get("/health/")
        self.assert_status(
            response,
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "all unhealthy",
        )
        self.assertEqual(response.data["status"], "unhealthy")
        self.assertEqual(response.data["services"]["database"]["status"], "unhealthy")
        self.assertEqual(response.data["services"]["s3"]["status"], "unhealthy")
        self.assertEqual(response.data["services"]["rabbitmq"]["status"], "unhealthy")
