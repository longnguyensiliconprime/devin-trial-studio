from rest_framework.permissions import BasePermission


class _RolePermission(BasePermission):
    role = ""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role == self.role)


class IsAdmin(_RolePermission):
    role = "admin"


class IsInstructor(_RolePermission):
    role = "instructor"


class IsMember(_RolePermission):
    role = "member"


class IsInstructorOrAdmin(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role in {"instructor", "admin"})
