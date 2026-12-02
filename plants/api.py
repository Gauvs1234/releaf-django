from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import (
    CreateAPIView,
    ListAPIView,
    RetrieveAPIView,
    RetrieveUpdateAPIView,
)
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import (
    AdoptionRequest,
    Conversation,
    Favorite,
    FcmDevice,
    Message,
    Plant,
    Profile,
    Review,
    UserNotification,
)
from .permissions import IsOwnerOrReadOnly, IsReviewOwnerOrReadOnly
from .recommendations import get_recommended_plants
from .realtime import broadcast_message
from .serializers import (
    AdoptionRequestSerializer,
    ConversationSerializer,
    FavoriteSerializer,
    FcmDeviceRegistrationSerializer,
    MessageSerializer,
    PlantSerializer,
    ProfileSerializer,
    PublicProfileSerializer,
    RegisterSerializer,
    ReviewSerializer,
    UserNotificationSerializer,
)


class ApiTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        data["user"] = {
            "id": self.user.pk,
            "username": self.user.get_username(),
        }
        return data


class LoginView(TokenObtainPairView):
    serializer_class = ApiTokenObtainPairSerializer
    permission_classes = [AllowAny]
    authentication_classes = []


class RegisterView(CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        Profile.objects.get_or_create(user=user)
        refresh = ApiTokenObtainPairSerializer.get_token(user)
        return Response(
            {
                "refresh": str(refresh),
                "access": str(refresh.access_token),
                "user": {
                    "id": user.pk,
                    "username": user.get_username(),
                },
            },
            status=status.HTTP_201_CREATED,
        )


class PlantViewSet(viewsets.ModelViewSet):
    queryset = Plant.objects.all()
    serializer_class = PlantSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsOwnerOrReadOnly]

    def get_queryset(self):
        queryset = Plant.objects.all()
        if self.request.query_params.get("mine", "").lower() in {"true", "1"}:
            if not self.request.user.is_authenticated:
                return queryset.none()
            queryset = queryset.filter(owner=self.request.user)
        return queryset

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class FavoriteViewSet(viewsets.ModelViewSet):
    serializer_class = FavoriteSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return Favorite.objects.filter(user=self.request.user).select_related("plant")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ReviewViewSet(viewsets.ModelViewSet):
    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsReviewOwnerOrReadOnly]

    def get_queryset(self):
        queryset = Review.objects.select_related("plant", "user")
        plant_id = self.request.query_params.get("plant")
        if plant_id is not None:
            if not plant_id.isdecimal():
                return queryset.none()
            queryset = queryset.filter(plant_id=int(plant_id))
        if self.request.query_params.get("mine", "").lower() in {"true", "1"}:
            if not self.request.user.is_authenticated:
                return queryset.none()
            queryset = queryset.filter(user=self.request.user)
        return queryset

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ConversationViewSet(viewsets.ModelViewSet):
    serializer_class = ConversationSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        latest_message = Message.objects.filter(
            conversation_id=OuterRef("pk"),
        ).order_by("-created_at", "-pk")
        return (
            Conversation.objects.filter(
                Q(participant_one=self.request.user)
                | Q(participant_two=self.request.user)
            )
            .select_related("participant_one", "participant_two", "plant")
            .annotate(last_message=Subquery(latest_message.values("text")[:1]))
            .order_by("-updated_at", "-pk")
        )


class MessageViewSet(viewsets.ModelViewSet):
    serializer_class = MessageSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        queryset = (
            Message.objects.filter(
                Q(sender=self.request.user) | Q(receiver=self.request.user)
            )
            .select_related("conversation", "sender", "receiver")
            .order_by("created_at", "pk")
        )
        conversation_id = self.request.query_params.get("conversation")
        if conversation_id is not None:
            if not conversation_id.isdecimal():
                return queryset.none()
            queryset = queryset.filter(conversation_id=int(conversation_id))
        return queryset

    def perform_create(self, serializer):
        message = serializer.save()
        broadcast_message(message)

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        message = self.get_object()
        if message.receiver_id != request.user.pk:
            raise PermissionDenied("Only the recipient can mark this message as read.")
        if not message.is_read:
            message.is_read = True
            message.save(update_fields=["is_read"])
        return Response(self.get_serializer(message).data)


class AdoptionRequestViewSet(viewsets.ModelViewSet):
    serializer_class = AdoptionRequestSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        return (
            AdoptionRequest.objects.filter(
                Q(adopter=self.request.user) | Q(plant__owner=self.request.user)
            )
            .select_related("plant", "adopter", "plant__owner")
            .order_by("-created_at", "-pk")
        )

    def perform_create(self, serializer):
        with transaction.atomic():
            plant = get_object_or_404(
                Plant.objects.select_for_update(),
                pk=serializer.validated_data["plant"].pk,
            )
            if plant.owner_id == self.request.user.pk:
                raise ValidationError({"plant": "You cannot request to adopt your own plant."})
            if plant.status != "AVAILABLE":
                raise ValidationError(
                    {"plant": "This plant is not currently available for adoption."}
                )
            serializer.save(
                plant=plant,
                adopter=self.request.user,
            )
            plant.status = "PENDING"
            plant.save(update_fields=["status"])

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        return self._finish_request(request, pk, accepted=True)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._finish_request(request, pk, accepted=False)

    def _finish_request(self, request, pk, accepted):
        request_id = self.get_object().pk
        with transaction.atomic():
            adoption_request = get_object_or_404(
                AdoptionRequest.objects.select_for_update().select_related("plant"),
                pk=request_id,
            )
            plant = Plant.objects.select_for_update().get(pk=adoption_request.plant_id)
            if plant.owner_id != request.user.pk:
                raise PermissionDenied("Only the plant owner can decide this request.")
            if (
                adoption_request.status != AdoptionRequest.STATUS_PENDING
                or plant.status != "PENDING"
            ):
                raise ValidationError("This adoption request is no longer pending.")

            adoption_request.status = (
                AdoptionRequest.STATUS_ACCEPTED
                if accepted
                else AdoptionRequest.STATUS_REJECTED
            )
            adoption_request.save(update_fields=["status"])
            plant.status = "ADOPTED" if accepted else "AVAILABLE"
            plant.adopted_by = adoption_request.adopter if accepted else None
            plant.save(update_fields=["status", "adopted_by"])
        return Response(self.get_serializer(adoption_request).data)


class UserNotificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = UserNotificationSerializer

    def get_queryset(self):
        return UserNotification.objects.filter(user=self.request.user)

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        if not notification.is_read:
            notification.is_read = True
            notification.save(update_fields=["is_read"])
        return Response(self.get_serializer(notification).data)

    @action(detail=False, methods=["post"])
    def mark_all_read(self, request):
        self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response(status=status.HTTP_204_NO_CONTENT)


class FcmDeviceRegistrationView(APIView):
    def post(self, request):
        serializer = FcmDeviceRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        FcmDevice.objects.update_or_create(
            token=serializer.validated_data["token"],
            defaults={"user": request.user},
        )
        return Response({"registered": True}, status=status.HTTP_200_OK)

    def delete(self, request):
        serializer = FcmDeviceRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        FcmDevice.objects.filter(
            user=request.user,
            token=serializer.validated_data["token"],
        ).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class RecommendationListView(ListAPIView):
    serializer_class = PlantSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return [
            recommendation["plant"]
            for recommendation in get_recommended_plants(self.request.user)
        ]


class ProfileView(RetrieveUpdateAPIView):
    serializer_class = ProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return profile


class PublicProfileView(RetrieveAPIView):
    serializer_class = PublicProfileSerializer
    permission_classes = [AllowAny]

    def get_object(self):
        user = get_object_or_404(get_user_model(), pk=self.kwargs["user_id"])
        profile, _ = Profile.objects.get_or_create(user=user)
        return profile
