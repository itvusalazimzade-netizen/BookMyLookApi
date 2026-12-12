from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from notifications.serializers import NotificationReadAllSerializer, NotificationSerializer
from notifications.services import (
    list_user_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)


@extend_schema(
    tags=["Notifications"],
    parameters=[
        OpenApiParameter(
            name="is_read",
            type=bool,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Optional read-status filter ('true' or 'false').",
        ),
    ],
    responses={200: NotificationSerializer(many=True)},
)
class NotificationListView(ListAPIView):
    """List paginated notifications belonging to the authenticated user."""

    permission_classes = (IsAuthenticated,)
    serializer_class = NotificationSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_user_notifications(
            self.request.user,
            is_read_raw=self.request.query_params.get("is_read"),
        )


@extend_schema(tags=["Notifications"], request=None, responses={200: NotificationSerializer})
class NotificationReadView(APIView):
    """Mark a single notification owned by the authenticated user as read."""

    permission_classes = (IsAuthenticated,)

    def patch(self, request, notification_id: int):
        notification = mark_notification_read(request.user, notification_id)
        return Response(NotificationSerializer(notification).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Notifications"],
    request=None,
    responses={200: NotificationReadAllSerializer},
)
class NotificationReadAllView(APIView):
    """Mark all unread notifications for the authenticated user as read."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        updated_count = mark_all_notifications_read(request.user)
        return Response({"updated_count": updated_count}, status=status.HTTP_200_OK)
