from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from .models import CustomUser, UserName
from django.contrib.auth import login
from rest_framework import permissions, viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError, ParseError
from knox.models import AuthToken
from knox.views import LoginView as KnoxLoginView
from .serializers import (
    ProfileSerializer,
    UserSerializer,
    GroupSerializer,
    LoginSerializer,
    MessengerLoginSerializer,
    UserNameSerializer,
    UserNameCreateSerializer,
)
from .messenger import (
    MessengerAuthError,
    MessengerConfigError,
    get_or_create_messenger_user,
    get_provider,
)
from rest_framework.authtoken.serializers import AuthTokenSerializer
from drf_spectacular.utils import (
    extend_schema,
    OpenApiResponse,
    OpenApiExample,
    extend_schema_view,
)
from rest_framework import serializers


# Response schemas for authentication endpoints
class LoginResponseSerializer(serializers.Serializer):
    # Knox returns only the token and its expiry unless REST_KNOX["USER_SERIALIZER"] is set.
    token = serializers.CharField(help_text="Authentication token")
    expiry = serializers.DateTimeField(help_text="Token expiry time")


class RegisterResponseSerializer(serializers.Serializer):
    user = UserSerializer(help_text="User information")
    token = serializers.CharField(help_text="Authentication token")


@extend_schema_view(
    post=extend_schema(
        summary="Login with username and password to obtain a Knox token",
        description="Authenticate user credentials and return an authentication token for API access",
        request=LoginSerializer,
        responses={
            200: LoginResponseSerializer,
            400: OpenApiResponse(description="Invalid credentials or validation error"),
            401: OpenApiResponse(description="Authentication failed"),
        },
        examples=[
            OpenApiExample(
                "Login Example",
                value={"username": "testuser", "password": "yourpassword"},
                request_only=True,
            ),
            OpenApiExample(
                "Login Response Example",
                value={
                    "token": "knox_token_here",
                    "expiry": "2024-12-31T23:59:59Z",
                },
                response_only=True,
            ),
        ],
    )
)
class LoginView(KnoxLoginView):
    permission_classes = (permissions.AllowAny,)

    def post(self, request, format=None) -> Response:
        serializer = AuthTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        login(request, user)
        return super(LoginView, self).post(request, format=None)


class MessengerLoginView(KnoxLoginView):
    """Exchange messenger mini-app initData for the same Knox token as password login."""

    permission_classes = (permissions.AllowAny,)
    serializer_class = MessengerLoginSerializer

    def post(self, request, provider, format=None) -> Response:
        adapter = get_provider(provider)
        if adapter is None:
            return Response(
                {"detail": "Unknown messenger provider."},
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = MessengerLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            identity = adapter.authenticate(
                serializer.validated_data["init_data"], request=request
            )
            user = get_or_create_messenger_user(identity)
        except MessengerConfigError:
            return Response(
                {"detail": "Messenger authentication is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except MessengerAuthError:
            return Response(
                {"detail": "Invalid messenger authentication data."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            return Response(
                {"detail": "Invalid messenger authentication data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user.is_active:
            return Response(
                {"detail": "Invalid messenger authentication data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        login(request, user)
        return super().post(request, format=None)


class AuthViewSet(viewsets.GenericViewSet):
    permission_classes = [AllowAny]
    serializer_class = UserSerializer

    def get_queryset(self):
        return CustomUser.objects.all()  # Required for DRF to show in the API root

    @extend_schema(
        request=UserSerializer,
        summary="Register a new user account",
        description="Create a new user account with username, password, email, and optional personal information. Returns user data and authentication token upon successful registration.",
        responses={
            201: RegisterResponseSerializer,
            400: OpenApiResponse(description="Validation error or user already exists"),
        },
        examples=[
            OpenApiExample(
                "Register Example",
                value={
                    "username": "newuser",
                    "password": "yourpassword",
                    "password2": "yourpassword",
                    "email": "newuser@example.com",
                    "display_name": "New User",
                },
                request_only=True,
            ),
            OpenApiExample(
                "Register Response Example",
                value={
                    "user": {
                        "username": "newuser",
                        "email": "newuser@example.com",
                        "display_name": "New User",
                    },
                    "token": "knox_token_here",
                },
                response_only=True,
            ),
        ],
    )
    @action(methods=["post"], detail=False)
    def register(self, request) -> Response:
        """
        Register a new user with username, password, and email.
        Returns user data and Knox token upon successful registration.
        """
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            _, token = AuthToken.objects.create(user)
            return Response(
                {"user": UserSerializer(user).data, "token": token},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# Optionally, subclass Knox's LogoutView to add schema info
from knox.views import LogoutView as KnoxLogoutView


class EmptySerializer(serializers.Serializer):
    """Placeholder so APIViews without a body still have a named schema component."""


class LogoutView(KnoxLogoutView):
    serializer_class = EmptySerializer

    @extend_schema(
        summary="Logout current user",
        description="Invalidate the current user's authentication token. The user will need to login again to access protected endpoints.",
        responses={
            204: None,
            401: OpenApiResponse(description="Authentication required"),
        },
    )
    def post(self, request, *args, **kwargs) -> Response:
        return super().post(request, *args, **kwargs)


# Add LogoutAllView with proper schema
from knox.views import LogoutAllView as KnoxLogoutAllView


class LogoutAllView(KnoxLogoutAllView):
    serializer_class = EmptySerializer

    @extend_schema(
        summary="Logout from all devices",
        description="Invalidate all authentication tokens for the current user across all devices. The user will need to login again on any device to access protected endpoints.",
        responses={
            204: None,
            401: OpenApiResponse(description="Authentication required"),
        },
    )
    def post(self, request, *args, **kwargs) -> Response:
        return super().post(request, *args, **kwargs)


# Create a proper RegisterView for the register endpoint
from rest_framework.views import APIView


class RegisterView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        request=UserSerializer,
        summary="Register a new user account",
        description="Create a new user account with username, password, email, and optional personal information. Returns user data and authentication token upon successful registration.",
        responses={
            201: RegisterResponseSerializer,
            400: OpenApiResponse(description="Validation error or user already exists"),
        },
        examples=[
            OpenApiExample(
                "Register Example",
                value={
                    "username": "newuser",
                    "password": "yourpassword",
                    "password2": "yourpassword",
                    "email": "newuser@example.com",
                    "display_name": "New User",
                },
                request_only=True,
            ),
            OpenApiExample(
                "Register Response Example",
                value={
                    "user": {
                        "username": "newuser",
                        "email": "newuser@example.com",
                        "display_name": "New User",
                    },
                    "token": "knox_token_here",
                },
                response_only=True,
            ),
        ],
    )
    def post(self, request) -> Response:
        """
        Register a new user with username, password, and email.
        Returns user data and Knox token upon successful registration.
        """
        serializer = UserSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            _, token = AuthToken.objects.create(user)
            return Response(
                {"user": UserSerializer(user).data, "token": token},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@extend_schema_view(
    list=extend_schema(summary="List all users"),
    retrieve=extend_schema(summary="Retrieve a specific user by id"),
    create=extend_schema(summary="Create a new user"),
    update=extend_schema(summary="Update an existing user"),
    partial_update=extend_schema(summary="Partially update a user"),
    destroy=extend_schema(summary="Delete a user"),
)
class UserViewSet(viewsets.ModelViewSet):
    queryset = CustomUser.objects.all().order_by("-date_joined")
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated, permissions.IsAdminUser]
    lookup_field = "id"

    def perform_create(self, serializer) -> None:
        serializer.save()

    def _user_name_for_user(self, user, name_id):
        try:
            return UserName.objects.get(id=name_id, user=user)
        except (
            UserName.DoesNotExist,
            DjangoValidationError,
            ValueError,
            TypeError,
        ):
            return None

    @action(detail=True, methods=["get", "post"], url_path="names")
    def names(self, request, *args, **kwargs) -> Response | None:
        user: CustomUser = self.get_object()
        if request.method == "GET":
            serializer = UserNameSerializer(user.names, many=True)
            return Response(serializer.data)
        elif request.method == "POST":
            serializer = UserNameCreateSerializer(
                data=request.data, context={"request": request, "user": user}
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
            if serializer.validated_data.get("is_primary"):
                return Response({"status": "Created and made as primary"})
            return Response({"status": "Created"})
        return Response({"error": "Not supported"})

    @action(
        detail=True,
        methods=["get", "put", "patch", "delete"],
        url_path="names/(?P<name_id>[^/.]+)",
    )
    def get_edit_name(self, request, name_id=None, *args, **kwargs) -> Response:
        user: CustomUser = self.get_object()
        user_name = self._user_name_for_user(user, name_id)
        if user_name is None:
            return Response(
                {"error": "Name not found or doesn't belong to this user"},
                status=status.HTTP_404_NOT_FOUND,
            )

        if request.method == "GET":
            serializer = UserNameSerializer(user_name)
            return Response(serializer.data)
        if request.method == "DELETE":
            user_name.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        serializer = UserNameSerializer(
            user_name, data=request.data, partial=request.method == "PATCH"
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"status": "updated", "data": serializer.data})


@extend_schema_view(
    list=extend_schema(summary="List all groups"),
    retrieve=extend_schema(summary="Retrieve a specific group by ID"),
    create=extend_schema(summary="Create a new group"),
    update=extend_schema(summary="Update an existing group"),
    partial_update=extend_schema(summary="Partially update a group"),
    destroy=extend_schema(summary="Delete a group"),
)
class GroupViewSet(viewsets.ModelViewSet):
    queryset = Group.objects.all().order_by("name")
    serializer_class = GroupSerializer
    permission_classes = [permissions.IsAuthenticated, permissions.IsAdminUser]


# TODO: add remove account
@extend_schema_view(
    retrieve=extend_schema(summary="Retrieve the user's profile by id"),
)
class ProfileViewSet(viewsets.mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = CustomUser.objects.all()
    serializer_class = ProfileSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "id"

    @extend_schema(
        summary="Get or update the current user's profile",
        description="GET: Retrieve the current user's profile. POST: Update the current user's profile information.",
    )
    @action(detail=False, methods=["get", "post"], serializer_class=ProfileSerializer)
    def me(self, request) -> Response | None:
        if request.method == "GET":
            serializer = self.get_serializer(self.request.user)
            return Response(serializer.data)
        elif request.method == "POST":
            serializer = self.get_serializer(
                self.request.user, data=request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=200)
