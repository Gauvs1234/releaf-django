from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .models import AdoptionRequest, Message, Review, UserNotification
from .notifications import create_notification


@receiver(post_save, sender=Message)
def notify_message_recipient(sender, instance, created, **kwargs):
    if not created:
        return
    create_notification(
        user=instance.receiver,
        notification_type=UserNotification.NEW_MESSAGE,
        title="New message",
        body=f"New message from {instance.sender.get_username()}.",
        data={
            "screen": "chat",
            "conversation_id": instance.conversation_id,
        },
    )


@receiver(pre_save, sender=AdoptionRequest)
def remember_adoption_request_status(sender, instance, **kwargs):
    instance._previous_status = None
    if instance.pk:
        instance._previous_status = (
            sender.objects.filter(pk=instance.pk)
            .values_list("status", flat=True)
            .first()
        )


@receiver(post_save, sender=AdoptionRequest)
def notify_adoption_request_parties(sender, instance, created, **kwargs):
    if created:
        create_notification(
            user=instance.plant.owner,
            notification_type=UserNotification.ADOPTION_REQUEST,
            title="Adoption request",
            body=(
                f"{instance.adopter.get_username()} requested "
                f"{instance.plant.name}."
            ),
            data={
                "screen": "adoption_requests",
                "request_id": instance.pk,
            },
        )
    elif (
        instance._previous_status == AdoptionRequest.STATUS_PENDING
        and instance.status in {
            AdoptionRequest.STATUS_ACCEPTED,
            AdoptionRequest.STATUS_REJECTED,
        }
    ):
        accepted = instance.status == AdoptionRequest.STATUS_ACCEPTED
        status_text = "accepted" if accepted else "rejected"
        create_notification(
            user=instance.adopter,
            notification_type=(
                UserNotification.REQUEST_ACCEPTED
                if accepted
                else UserNotification.REQUEST_REJECTED
            ),
            title=f"Request {status_text}",
            body=f"Your request for {instance.plant.name} was {status_text}.",
            data={
                "screen": "adoption_requests",
                "request_id": instance.pk,
            },
        )


@receiver(post_save, sender=Review)
def notify_plant_owner_of_review(sender, instance, created, **kwargs):
    if not created:
        return
    create_notification(
        user=instance.plant.owner,
        notification_type=UserNotification.REVIEW_RECEIVED,
        title="Review received",
        body=f"{instance.user.get_username()} reviewed {instance.plant.name}.",
        data={
            "screen": "plant_details",
            "plant_id": instance.plant_id,
        },
    )
