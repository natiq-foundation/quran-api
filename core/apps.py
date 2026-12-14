from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        # Importing the module registers OrderingFieldExtension with drf-spectacular.
        import api.schema_hooks  # noqa: F401
