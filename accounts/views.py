from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, RetrieveUpdateAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from accounts.serializers import (
    DeviceTokenDeleteSerializer,
    DeviceTokenSerializer,
    DeviceTokenUpsertSerializer,
    LoginResponseSerializer,
    MeUpdateSerializer,
    RegisterSerializer,
    UserSerializer,
)
from accounts.services import delete_device_token, register_user, upsert_device_token
from accounts.tokens import BookMyLookTokenObtainPairSerializer
from config.exceptions import BusinessRuleError


@extend_schema(tags=["Auth"], request=RegisterSerializer, responses={201: UserSerializer})
class RegisterView(GenericAPIView):
    """Self-register a CUSTOMER or OWNER account."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = RegisterSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = register_user(**serializer.validated_data)
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["Auth"], responses={200: LoginResponseSerializer})
class LoginView(TokenObtainPairView):
    """Authenticate credentials and return JWT pair plus user profile."""

    serializer_class = BookMyLookTokenObtainPairSerializer


@extend_schema(tags=["Auth"])
class RefreshTokenView(TokenRefreshView):
    """Rotate refresh token and issue a fresh access token."""


@extend_schema(tags=["Auth"])
class MeView(RetrieveUpdateAPIView):
    """Retrieve or partially update the authenticated user's profile."""

    permission_classes = (IsAuthenticated,)
    serializer_class = MeUpdateSerializer
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return self.request.user


class DeviceTokenView(GenericAPIView):
    """Register/upsert or remove an Expo push notification token for the current user."""

    permission_classes = (IsAuthenticated,)
    serializer_class = DeviceTokenUpsertSerializer

    @extend_schema(
        tags=["Auth"],
        request=DeviceTokenUpsertSerializer,
        responses={201: DeviceTokenSerializer},
    )
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        device_token = upsert_device_token(request.user, **serializer.validated_data)
        return Response(
            DeviceTokenSerializer(device_token).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=["Auth"],
        parameters=[
            OpenApiParameter(
                name="expo_push_token",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Expo push token to remove (may alternatively be sent in JSON body).",
            ),
        ],
        request=DeviceTokenDeleteSerializer,
        responses={204: None},
    )
    def delete(self, request):
        token = request.query_params.get("expo_push_token")
        if not token and isinstance(request.data, dict):
            token = request.data.get("expo_push_token")
        if not isinstance(token, str) or not token.strip():
            raise BusinessRuleError({"expo_push_token": "expo_push_token is required."})

        delete_device_token(request.user, token)
        return Response(status=status.HTTP_204_NO_CONTENT)
