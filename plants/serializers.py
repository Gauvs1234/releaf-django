from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import (
    AdoptionRequest,
    Conversation,
    Favorite,
    Message,
    Plant,
    Profile,
    Review,
    UserNotification,
)


class RegisterSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ("id", "username", "email", "password")
        extra_kwargs = {"password": {"write_only": True}}

    def validate_password(self, value):
        user = get_user_model()(username=self.initial_data.get("username", ""))
        try:
            validate_password(value, user=user)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error
        return value

    def create(self, validated_data):
        return get_user_model().objects.create_user(**validated_data)


class PlantSerializer(serializers.ModelSerializer):
    owner_username = serializers.CharField(source="owner.username", read_only=True)
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = Plant
        fields = "__all__"
        read_only_fields = ("owner", "owner_username", "is_owner", "adopted_by", "status")

    def get_is_owner(self, obj):
        user = self.context["request"].user
        return user.is_authenticated and obj.owner_id == user.pk


class FavoriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Favorite
        fields = "__all__"
        read_only_fields = ("user", "created_at")

    def validate_plant(self, plant):
        request = self.context["request"]
        if plant.owner_id == request.user.pk:
            raise serializers.ValidationError("You cannot favorite your own plant.")
        if (
            self.instance is None
            and Favorite.objects.filter(user=request.user, plant=plant).exists()
        ):
            raise serializers.ValidationError("This plant is already in your favorites.")
        return plant


class ReviewSerializer(serializers.ModelSerializer):
    plant_name = serializers.CharField(source="plant.name", read_only=True)
    is_current_user_review = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = "__all__"
        read_only_fields = ("user", "plant_name", "is_current_user_review")

    def get_is_current_user_review(self, obj):
        user = self.context["request"].user
        return user.is_authenticated and obj.user_id == user.pk

    def validate(self, attrs):
        plant = attrs.get("plant", self.instance.plant if self.instance else None)
        if plant is None or plant.adopted_by_id != self.context["request"].user.pk:
            raise serializers.ValidationError(
                {"plant": "Only the recorded adopter can review this plant."}
            )
        return attrs


class ConversationSerializer(serializers.ModelSerializer):
    plant = serializers.PrimaryKeyRelatedField(queryset=Plant.objects.all())
    other_user_id = serializers.SerializerMethodField()
    other_username = serializers.SerializerMethodField()
    plant_name = serializers.CharField(
        source="plant.name",
        read_only=True,
        allow_null=True,
    )
    last_message = serializers.CharField(read_only=True, allow_null=True)

    class Meta:
        model = Conversation
        fields = "__all__"
        read_only_fields = (
            "participant_one",
            "participant_two",
            "created_at",
            "updated_at",
            "other_user_id",
            "other_username",
            "plant_name",
            "last_message",
        )

    def get_other_user_id(self, obj):
        user = self.context["request"].user
        if obj.participant_one_id == user.pk:
            return obj.participant_two_id
        return obj.participant_one_id

    def get_other_username(self, obj):
        user = self.context["request"].user
        if obj.participant_one_id == user.pk:
            return obj.participant_two.get_username()
        return obj.participant_one.get_username()

    def validate_plant(self, plant):
        if plant.owner_id == self.context["request"].user.pk:
            raise serializers.ValidationError(
                "You cannot start a conversation about your own plant."
            )
        return plant

    def create(self, validated_data):
        request_user = self.context["request"].user
        owner = validated_data["plant"].owner
        participant_one, participant_two = sorted(
            (request_user, owner),
            key=lambda participant: participant.pk,
        )
        conversation, _ = Conversation.objects.get_or_create(
            participant_one=participant_one,
            participant_two=participant_two,
            plant=validated_data["plant"],
        )
        return conversation


class MessageSerializer(serializers.ModelSerializer):
    sender_username = serializers.CharField(source="sender.username", read_only=True)

    class Meta:
        model = Message
        fields = "__all__"
        read_only_fields = (
            "sender",
            "sender_username",
            "receiver",
            "is_read",
            "created_at",
        )

    def validate_conversation(self, conversation):
        user_id = self.context["request"].user.pk
        if user_id not in (conversation.participant_one_id, conversation.participant_two_id):
            raise serializers.ValidationError(
                "You must be a participant in this conversation."
            )
        return conversation

    def create(self, validated_data):
        sender = self.context["request"].user
        conversation = validated_data["conversation"]
        receiver = (
            conversation.participant_two
            if conversation.participant_one_id == sender.pk
            else conversation.participant_one
        )
        message = Message.objects.create(
            **validated_data,
            sender=sender,
            receiver=receiver,
        )
        conversation.save(update_fields=["updated_at"])
        return message


class AdoptionRequestSerializer(serializers.ModelSerializer):
    plant_name = serializers.CharField(source="plant.name", read_only=True)
    adopter_username = serializers.CharField(source="adopter.username", read_only=True)
    plant_owner_id = serializers.IntegerField(source="plant.owner_id", read_only=True)
    is_current_adopter = serializers.SerializerMethodField()
    is_plant_owner = serializers.SerializerMethodField()

    class Meta:
        model = AdoptionRequest
        fields = "__all__"
        read_only_fields = (
            "adopter",
            "status",
            "created_at",
            "plant_name",
            "adopter_username",
            "plant_owner_id",
            "is_current_adopter",
            "is_plant_owner",
        )

    def get_is_current_adopter(self, obj):
        return obj.adopter_id == self.context["request"].user.pk

    def get_is_plant_owner(self, obj):
        return obj.plant.owner_id == self.context["request"].user.pk

    def validate_plant(self, plant):
        if plant.status != "AVAILABLE":
            raise serializers.ValidationError(
                "This plant is not currently available for adoption."
            )
        if plant.owner_id == self.context["request"].user.pk:
            raise serializers.ValidationError(
                "You cannot request to adopt your own plant."
            )
        return plant


class ProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = Profile
        fields = "__all__"
        read_only_fields = ("user",)


class PublicProfileSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = Profile
        fields = ("user", "username", "city", "bio", "image")
        read_only_fields = fields


class UserNotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserNotification
        fields = (
            "id",
            "notification_type",
            "title",
            "body",
            "data",
            "created_at",
            "is_read",
        )
        read_only_fields = fields


class FcmDeviceRegistrationSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=4096, trim_whitespace=True)
