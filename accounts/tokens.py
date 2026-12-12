from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from accounts.serializers import UserSerializer


class BookMyLookTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Issue SimpleJWT access/refresh tokens with role, user_id, and full_name claims."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = f"ROLE_{user.role}"
        token["user_id"] = user.id
        token["full_name"] = user.full_name
        return token

    def validate(self, attrs):
        username_attr = attrs.get(self.username_field, "")
        cleaned_attrs = {**attrs, self.username_field: username_attr.strip()}
        data = super().validate(cleaned_attrs)
        data["user"] = UserSerializer(self.user).data
        return data
