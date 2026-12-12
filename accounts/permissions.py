from rest_framework.permissions import BasePermission

from accounts.models import User


class _HasRole(BasePermission):
    """Base permission checking authenticated user membership in `allowed_roles`."""

    allowed_roles: tuple[str, ...] = ()

    def has_permission(self, request, view) -> bool:
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.role in self.allowed_roles
        )


class IsCustomer(_HasRole):
    allowed_roles = (User.Role.CUSTOMER,)


class IsStaff(_HasRole):
    allowed_roles = (User.Role.STAFF,)


class IsOwner(_HasRole):
    allowed_roles = (User.Role.OWNER,)


class IsAdmin(_HasRole):
    allowed_roles = (User.Role.ADMIN,)


class IsStaffOrSalonOwner(_HasRole):
    """Allow STAFF or OWNER at route level; salon-level ownership is checked downstream."""

    allowed_roles = (User.Role.STAFF, User.Role.OWNER)
