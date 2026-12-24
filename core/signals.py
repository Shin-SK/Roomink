"""Compatibility for existing account provisioning paths."""
from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import CastLoginInvitation, StoreMembership, UserProfile


@receiver(user_logged_in)
def clear_cast_invitation(sender, user, **kwargs):
    CastLoginInvitation.objects.filter(user=user).delete()


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def invalidate_changed_password(sender, instance, created, update_fields, raw=False, **kwargs):
    if raw or created or (update_fields is not None and "password" not in update_fields):
        return
    invitations = CastLoginInvitation.objects.filter(user=instance)
    if update_fields is not None:
        invitations.delete()
    elif invitation := invitations.first():
        if not instance.check_password(invitation.secret):
            invitation.delete()


@receiver(post_save, sender=UserProfile)
def provision_initial_membership(sender, instance, created, raw=False, **kwargs):
    if raw or not instance.store_id or instance.role not in ("staff", "manager"):
        return
    if created:
        StoreMembership.objects.get_or_create(
            user_id=instance.user_id, store_id=instance.store_id,
            defaults={"role": instance.role},
        )
