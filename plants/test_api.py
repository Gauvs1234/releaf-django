from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse
from rest_framework.test import APIClient

from .models import (
    AdoptionRequest,
    Conversation,
    Favorite,
    FcmDevice,
    Plant,
    Profile,
    Review,
    UserNotification,
)


class ApiEndpointTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="endpoint-owner",
            password="SecurePassword!123",
        )
        self.adopter = user_model.objects.create_user(
            username="endpoint-adopter",
            password="SecurePassword!123",
        )
        self.plant = Plant.objects.create(
            name="API Plant",
            species="Dracaena",
            age=2,
            care_tips="Water sparingly.",
            location="Chandigarh",
            image="plants/api-plant.jpg",
            owner=self.owner,
        )
        self.client = APIClient()

    def test_registration_and_login_return_jwt_pair_and_bearer_auth_works(self):
        register_response = self.client.post(
            reverse("api-register"),
            {
                "username": "new-api-user",
                "email": "new@example.com",
                "password": "UniquePassword!458",
            },
            format="json",
        )

        self.assertEqual(register_response.status_code, 201)
        self.assertTrue(register_response.data["access"])
        self.assertTrue(register_response.data["refresh"])
        user = get_user_model().objects.get(username="new-api-user")
        self.assertTrue(Profile.objects.filter(user=user).exists())

        invalid_login = self.client.post(
            reverse("api-login"),
            {"username": "new-api-user", "password": "incorrect"},
            format="json",
        )
        self.assertEqual(invalid_login.status_code, 401)

        login_response = self.client.post(
            reverse("api-login"),
            {"username": "new-api-user", "password": "UniquePassword!458"},
            format="json",
        )
        self.assertEqual(login_response.status_code, 200)
        self.assertTrue(login_response.data["access"])
        self.assertTrue(login_response.data["refresh"])
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {login_response.data['access']}"
        )
        profile_response = self.client.get(reverse("api-profile"))
        self.assertEqual(profile_response.status_code, 200)
        self.assertEqual(profile_response.data["user"], user.pk)
        self.assertEqual(
            self.client.get(reverse("api-recommendations")).status_code,
            200,
        )
        refresh_response = self.client.post(
            reverse("api-token-refresh"),
            {"refresh": login_response.data["refresh"]},
            format="json",
        )
        self.assertEqual(refresh_response.status_code, 200)
        self.assertTrue(refresh_response.data["access"])

    def test_profile_preferences_can_be_updated(self):
        self.client.force_authenticate(user=self.adopter)

        response = self.client.patch(
            reverse("api-profile"),
            {
                "city": "Ludhiana",
                "bio": "I enjoy caring for plants.",
                "preferred_care_level": "easy",
                "preferred_size": "small",
                "preferred_environment": "indoor",
                "sunlight_preference": "indirect",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["city"], "Ludhiana")
        self.assertEqual(response.data["preferred_environment"], "indoor")
        self.assertEqual(response.data["sunlight_preference"], "indirect")

    def test_favorites_are_private_and_bound_to_authenticated_user(self):
        response = self.client.post(
            reverse("favorite-list"),
            {"plant": self.plant.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

        self.client.force_authenticate(user=self.adopter)
        response = self.client.post(
            reverse("favorite-list"),
            {"plant": self.plant.pk, "user": self.owner.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        favorite = Favorite.objects.get()
        self.assertEqual(favorite.user, self.adopter)
        self.assertEqual(
            self.client.post(
                reverse("favorite-list"),
                {"plant": self.plant.pk},
                format="json",
            ).status_code,
            400,
        )

        self.client.force_authenticate(user=self.owner)
        self.assertEqual(self.client.get(reverse("favorite-list")).data, [])

    def test_adoption_request_and_owner_decision_update_plant(self):
        self.client.force_authenticate(user=self.adopter)
        response = self.client.post(
            reverse("adoption-request-list"),
            {"plant": self.plant.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["plant_name"], self.plant.name)
        self.assertEqual(response.data["adopter_username"], self.adopter.username)
        self.assertTrue(response.data["is_current_adopter"])
        self.assertFalse(response.data["is_plant_owner"])
        adoption_request = AdoptionRequest.objects.get()
        self.plant.refresh_from_db()
        self.assertEqual(adoption_request.adopter, self.adopter)
        self.assertEqual(self.plant.status, "PENDING")

        self.client.force_authenticate(user=self.owner)
        owner_requests = self.client.get(reverse("adoption-request-list"))
        self.assertTrue(owner_requests.data[0]["is_plant_owner"])
        self.assertFalse(owner_requests.data[0]["is_current_adopter"])
        response = self.client.post(
            reverse("adoption-request-accept", args=[adoption_request.pk]),
        )
        self.assertEqual(response.status_code, 200)
        adoption_request.refresh_from_db()
        self.plant.refresh_from_db()
        self.assertEqual(adoption_request.status, AdoptionRequest.STATUS_ACCEPTED)
        self.assertEqual(self.plant.status, "ADOPTED")
        self.assertEqual(self.plant.adopted_by, self.adopter)

    def test_notification_events_are_created_for_all_supported_events(self):
        self.client.force_authenticate(user=self.adopter)
        adoption_response = self.client.post(
            reverse("adoption-request-list"),
            {"plant": self.plant.pk},
            format="json",
        )
        adoption_id = adoption_response.data["id"]
        self.assertTrue(
            UserNotification.objects.filter(
                user=self.owner,
                notification_type=UserNotification.ADOPTION_REQUEST,
            ).exists(),
        )

        self.client.force_authenticate(user=self.owner)
        self.client.post(reverse("adoption-request-accept", args=[adoption_id]))
        self.assertTrue(
            UserNotification.objects.filter(
                user=self.adopter,
                notification_type=UserNotification.REQUEST_ACCEPTED,
            ).exists(),
        )

        rejected_plant = Plant.objects.create(
            name="Rejected Plant",
            species="Fern",
            age=1,
            care_tips="Keep moist.",
            location="Chandigarh",
            image="plants/rejected-plant.jpg",
            owner=self.owner,
        )
        self.client.force_authenticate(user=self.adopter)
        rejected_response = self.client.post(
            reverse("adoption-request-list"),
            {"plant": rejected_plant.pk},
            format="json",
        )
        self.client.force_authenticate(user=self.owner)
        self.client.post(
            reverse("adoption-request-reject", args=[rejected_response.data["id"]]),
        )
        self.assertTrue(
            UserNotification.objects.filter(
                user=self.adopter,
                notification_type=UserNotification.REQUEST_REJECTED,
            ).exists(),
        )

        self.client.force_authenticate(user=self.adopter)
        conversation_response = self.client.post(
            reverse("conversation-list"),
            {"plant": self.plant.pk},
            format="json",
        )
        self.client.post(
            reverse("message-list"),
            {
                "conversation": conversation_response.data["id"],
                "text": "Hello",
            },
            format="json",
        )
        self.assertTrue(
            UserNotification.objects.filter(
                user=self.owner,
                notification_type=UserNotification.NEW_MESSAGE,
            ).exists(),
        )

        self.client.post(
            reverse("review-list"),
            {
                "plant": self.plant.pk,
                "rating": 5,
                "comment": "Great plant.",
            },
            format="json",
        )
        self.assertTrue(
            UserNotification.objects.filter(
                user=self.owner,
                notification_type=UserNotification.REVIEW_RECEIVED,
            ).exists(),
        )

    def test_notifications_and_fcm_devices_are_private_and_can_be_managed(self):
        self.assertEqual(
            self.client.get(reverse("notification-list")).status_code,
            401,
        )
        self.client.force_authenticate(user=self.adopter)
        device_response = self.client.post(
            reverse("api-push-devices"),
            {"token": "test-fcm-token"},
            format="json",
        )
        self.assertEqual(device_response.status_code, 200)
        self.assertEqual(FcmDevice.objects.get().user, self.adopter)

        notification = UserNotification.objects.create(
            user=self.adopter,
            notification_type=UserNotification.NEW_MESSAGE,
            title="New message",
            body="A new message arrived.",
            data={"screen": "chat"},
        )
        response = self.client.get(reverse("notification-list"))
        self.assertEqual([item["id"] for item in response.data], [notification.pk])
        self.client.force_authenticate(user=self.owner)
        self.assertEqual(self.client.get(reverse("notification-list")).data, [])
        self.assertEqual(
            self.client.delete(
                reverse("api-push-devices"),
                {"token": "test-fcm-token"},
                format="json",
            ).status_code,
            204,
        )
        self.assertTrue(FcmDevice.objects.filter(token="test-fcm-token").exists())

        self.client.force_authenticate(user=self.adopter)
        response = self.client.post(
            reverse("notification-mark-read", args=[notification.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_read"])
        another_notification = UserNotification.objects.create(
            user=self.adopter,
            notification_type=UserNotification.REVIEW_RECEIVED,
            title="Review received",
            body="A review arrived.",
        )
        response = self.client.post(reverse("notification-mark-all-read"))
        self.assertEqual(response.status_code, 204)
        another_notification.refresh_from_db()
        self.assertTrue(another_notification.is_read)

    def test_recommendations_response_contains_serialized_plant_data(self):
        Profile.objects.create(
            user=self.adopter,
            preferred_care_level="easy",
        )
        self.client.force_authenticate(user=self.adopter)

        response = self.client.get(reverse("api-recommendations"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]["id"], self.plant.pk)
        self.assertEqual(response.data[0]["name"], self.plant.name)

    def test_plant_detail_includes_owner_name_and_public_profile_is_readable(self):
        Profile.objects.create(
            user=self.owner,
            city="Chandigarh",
            bio="Plant enthusiast.",
        )

        plant_response = self.client.get(
            reverse("plant-detail", args=[self.plant.pk]),
        )
        profile_response = self.client.get(
            reverse("api-public-profile", args=[self.owner.pk]),
        )

        self.assertEqual(plant_response.status_code, 200)
        self.assertEqual(plant_response.data["owner_username"], self.owner.username)
        self.assertFalse(plant_response.data["is_owner"])
        self.assertEqual(profile_response.status_code, 200)
        self.assertEqual(profile_response.data["username"], self.owner.username)
        self.assertEqual(profile_response.data["city"], "Chandigarh")

        self.client.force_authenticate(user=self.owner)
        own_plant_response = self.client.get(
            reverse("plant-detail", args=[self.plant.pk]),
        )
        self.assertTrue(own_plant_response.data["is_owner"])
        my_plants_response = self.client.get(reverse("plant-list"), {"mine": "true"})
        self.assertEqual([plant["id"] for plant in my_plants_response.data], [self.plant.pk])

    def test_conversations_messages_and_reviews_use_authenticated_identity(self):
        self.client.force_authenticate(user=self.adopter)
        response = self.client.post(
            reverse("conversation-list"),
            {"plant": self.plant.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        conversation = Conversation.objects.get()
        old_activity = timezone.now() - timedelta(days=1)
        Conversation.objects.filter(pk=conversation.pk).update(updated_at=old_activity)

        response = self.client.post(
            reverse("message-list"),
            {"conversation": conversation.pk, "text": "Hello"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["sender"], self.adopter.pk)
        self.assertEqual(response.data["receiver"], self.owner.pk)
        conversation.refresh_from_db()
        self.assertGreater(conversation.updated_at, old_activity)

        inbox_response = self.client.get(reverse("conversation-list"))
        self.assertEqual(inbox_response.status_code, 200)
        self.assertEqual(inbox_response.data[0]["other_username"], self.owner.username)
        self.assertEqual(inbox_response.data[0]["plant_name"], self.plant.name)
        self.assertEqual(inbox_response.data[0]["last_message"], "Hello")
        conversation_messages = self.client.get(
            reverse("message-list"),
            {"conversation": conversation.pk},
        )
        self.assertEqual(len(conversation_messages.data), 1)
        self.assertEqual(
            conversation_messages.data[0]["sender_username"],
            self.adopter.username,
        )

        self.client.force_authenticate(user=self.owner)
        response = self.client.post(
            reverse("message-mark-read", args=[response.data["id"]]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_read"])

        self.plant.status = "ADOPTED"
        self.plant.adopted_by = self.adopter
        self.plant.save(update_fields=["status", "adopted_by"])
        self.client.force_authenticate(user=self.adopter)
        response = self.client.post(
            reverse("review-list"),
            {
                "plant": self.plant.pk,
                "rating": 5,
                "comment": "Great plant.",
                "user": self.owner.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["is_current_user_review"])
        review = Review.objects.get()
        self.assertEqual(review.user, self.adopter)
        reviews_response = self.client.get(
            reverse("review-list"),
            {"plant": self.plant.pk},
        )
        self.assertEqual(len(reviews_response.data), 1)
        self.assertTrue(reviews_response.data[0]["is_current_user_review"])
        my_reviews_response = self.client.get(
            reverse("review-list"),
            {"mine": "true"},
        )
        self.assertEqual(len(my_reviews_response.data), 1)

        other_plant = Plant.objects.create(
            name="Unadopted Plant",
            species="Fern",
            age=1,
            care_tips="Keep moist.",
            location="Chandigarh",
            image="plants/unadopted-plant.jpg",
            owner=self.owner,
        )
        response = self.client.patch(
            reverse("review-detail", args=[review.pk]),
            {"plant": other_plant.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
