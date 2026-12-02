import logging
from threading import Lock

from django.conf import settings
from django.db import transaction

from .models import FcmDevice, UserNotification

logger = logging.getLogger(__name__)
_firebase_app_lock = Lock()


def create_notification(*, user, notification_type, title, body, data=None):
    notification = UserNotification.objects.create(
        user=user,
        notification_type=notification_type,
        title=title,
        body=body,
        data=data or {},
    )
    transaction.on_commit(
        lambda: send_push_notification(notification.pk),
    )
    return notification


def send_push_notification(notification_id):
    devices = list(
        FcmDevice.objects.filter(
            user__notifications__pk=notification_id,
        ).values_list("token", flat=True).distinct(),
    )
    if not devices:
        return

    credential_path = getattr(settings, "FIREBASE_CREDENTIALS", None)
    if not credential_path:
        logger.error(
            "Cannot send notification %s: FIREBASE_CREDENTIALS is not configured.",
            notification_id,
        )
        return

    try:
        import firebase_admin
        from firebase_admin import credentials, messaging

        notification = UserNotification.objects.get(pk=notification_id)
        try:
            app = firebase_admin.get_app()
        except ValueError:
            with _firebase_app_lock:
                try:
                    app = firebase_admin.get_app()
                except ValueError:
                    app = firebase_admin.initialize_app(
                        credentials.Certificate(credential_path),
                    )

        tokens = list(devices)
        for start in range(0, len(tokens), 500):
            batch = tokens[start:start + 500]
            message = messaging.MulticastMessage(
                notification=messaging.Notification(
                    title=notification.title,
                    body="Open Releaf to see the details.",
                ),
                data={
                    "notification_id": str(notification.pk),
                    "notification_type": notification.notification_type,
                    **{key: str(value) for key, value in notification.data.items()},
                },
                tokens=batch,
            )
            result = messaging.send_each_for_multicast(message, app=app)
            for token, response in zip(batch, result.responses):
                if response.success:
                    continue
                error = response.exception
                error_code = getattr(error, "code", None)
                if error_code in {
                    "messaging/registration-token-not-registered",
                    "messaging/invalid-registration-token",
                }:
                    FcmDevice.objects.filter(token=token).delete()
                logger.error(
                    "FCM delivery failed for notification %s: %s",
                    notification_id,
                    error,
                )
    except Exception:
        logger.exception("Could not send push notification %s.", notification_id)
