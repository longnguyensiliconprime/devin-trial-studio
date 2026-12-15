from rest_framework import serializers

from accounts.services import MIN_PASSWORD_LENGTH

PASSWORD_ERROR = f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự."


def user_json(user) -> dict:
    return {"id": user.id, "email": user.email, "fullName": user.full_name, "role": user.role}


class PasswordField(serializers.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("trim_whitespace", False)
        kwargs.setdefault("max_length", 128)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if len(value) < MIN_PASSWORD_LENGTH:
            raise serializers.ValidationError(PASSWORD_ERROR)
        return value


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = PasswordField()
    fullName = serializers.CharField(max_length=200)


class LoginSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=254)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class PasswordResetSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=254)


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200)
    newPassword = PasswordField()


class InstructorCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    fullName = serializers.CharField(max_length=200)
