from asgiref.sync import async_to_sync
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework.test import APIClient

from .models import Conversation, Message
from releaf_project.asgi import application


class ConversationWebSocketTests(TransactionTestCase):
    def setUp(self):
        user_model = get_user_model()
        self.adopter = user_model.objects.create_user(
            username="socket-adopter",
            password="SecurePassword!123",
        )
        self.owner = user_model.objects.create_user(
            username="socket-owner",
            password="SecurePassword!123",
        )
        self.outsider = user_model.objects.create_user(
            username="socket-outsider",
            password="SecurePassword!123",
        )
        self.conversation = Conversation.objects.create(
            participant_one=self.adopter,
            participant_two=self.owner,
        )

    def _authorization(self, user):
        return [
            (
                b"authorization",
                f"Bearer {RefreshToken.for_user(user).access_token}".encode(),
            ),
        ]

    def test_only_authenticated_conversation_participants_can_connect(self):
        async def connect():
            no_token = WebsocketCommunicator(
                application,
                f"/ws/chat/{self.conversation.pk}/",
            )
            unauthenticated, unauthenticated_code = await no_token.connect()

            outsider = WebsocketCommunicator(
                application,
                f"/ws/chat/{self.conversation.pk}/",
                headers=self._authorization(self.outsider),
            )
            outsider_connected, outsider_code = await outsider.connect()
            return unauthenticated, unauthenticated_code, outsider_connected, outsider_code

        unauthenticated, unauthenticated_code, outsider_connected, outsider_code = (
            async_to_sync(connect)()
        )

        self.assertFalse(unauthenticated)
        self.assertEqual(unauthenticated_code, 4401)
        self.assertFalse(outsider_connected)
        self.assertEqual(outsider_code, 4403)

    def test_message_is_persisted_and_sent_to_both_connected_participants(self):
        async def exchange_message():
            adopter = WebsocketCommunicator(
                application,
                f"/ws/chat/{self.conversation.pk}/",
                headers=self._authorization(self.adopter),
            )
            owner = WebsocketCommunicator(
                application,
                f"/ws/chat/{self.conversation.pk}/",
                headers=self._authorization(self.owner),
            )
            adopter_connected, adopter_code = await adopter.connect()
            owner_connected, owner_code = await owner.connect()
            await adopter.send_json_to({"type": "message", "text": "Hello live chat"})
            adopter_event = await adopter.receive_json_from()
            owner_event = await owner.receive_json_from()
            await adopter.disconnect()
            await owner.disconnect()
            return (
                adopter_connected,
                adopter_code,
                owner_connected,
                owner_code,
                adopter_event,
                owner_event,
            )

        (
            adopter_connected,
            adopter_code,
            owner_connected,
            owner_code,
            adopter_event,
            owner_event,
        ) = async_to_sync(exchange_message)()

        self.assertTrue(adopter_connected)
        self.assertTrue(owner_connected)
        self.assertIsNone(adopter_code)
        self.assertIsNone(owner_code)
        self.assertEqual(adopter_event, owner_event)
        self.assertEqual(adopter_event["type"], "message")
        self.assertEqual(adopter_event["message"]["text"], "Hello live chat")
        self.assertEqual(adopter_event["message"]["sender"], self.adopter.pk)
        self.assertEqual(adopter_event["message"]["receiver"], self.owner.pk)
        self.assertTrue(
            Message.objects.filter(
                conversation=self.conversation,
                sender=self.adopter,
                text="Hello live chat",
            ).exists()
        )

    def test_rest_message_is_broadcast_to_connected_participants(self):
        client = APIClient()
        client.force_authenticate(user=self.adopter)

        async def send_rest_message():
            owner = WebsocketCommunicator(
                application,
                f"/ws/chat/{self.conversation.pk}/",
                headers=self._authorization(self.owner),
            )
            connected, _ = await owner.connect()
            response = await sync_to_async(client.post, thread_sensitive=True)(
                "/api/messages/",
                {"conversation": self.conversation.pk, "text": "From REST"},
                format="json",
            )
            event = await owner.receive_json_from()
            await owner.disconnect()
            return connected, response.status_code, event

        connected, status_code, event = async_to_sync(send_rest_message)()

        self.assertTrue(connected)
        self.assertEqual(status_code, 201)
        self.assertEqual(event["type"], "message")
        self.assertEqual(event["message"]["text"], "From REST")
