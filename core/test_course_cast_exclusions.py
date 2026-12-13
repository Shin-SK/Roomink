from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from core.models import Cast, Course, Store
from core.serializers import CourseSerializer


class CourseCastExclusionsTest(TestCase):
    def test_backfill_preserves_scope_by_store_and_includes_future_casts(self):
        store = Store.objects.create(name="店舗")
        other_store = Store.objects.create(name="別店舗")
        allowed = Cast.objects.create(store=store, name="対象")
        excluded = Cast.objects.create(store=store, name="対象外")
        other = Cast.objects.create(store=other_store, name="別店舗担当")
        Cast.objects.create(store=store, name="フリー受付", is_booking_queue=True)
        limited = Course.objects.create(store=store, name="限定", duration=60, price=100)
        limited.target_casts.add(allowed)
        everyone = Course.objects.create(store=store, name="全員", duration=60, price=100)
        other_course = Course.objects.create(store=other_store, name="別店舗", duration=60, price=100)
        other_course.target_casts.add(other)

        migration = import_module("core.migrations.0120_course_cast_exclusions")
        migration.preserve_current_eligibility(apps, SimpleNamespace(connection=connection))
        for course in (limited, everyone, other_course):
            course.refresh_from_db()
        self.assertEqual(limited.excluded_cast_ids, [excluded.pk])
        self.assertEqual(everyone.excluded_cast_ids, [])
        self.assertEqual(other_course.excluded_cast_ids, [])
        self.assertEqual(list(limited.target_casts.all()), [allowed])
        newcomer = Cast.objects.create(store=store, name="新人")
        self.assertTrue(limited.allows_cast(allowed.pk))
        self.assertFalse(limited.allows_cast(excluded.pk))
        self.assertTrue(limited.allows_cast(newcomer.pk))

    def test_exclusions_reject_other_store_and_queue_but_allow_excluding_everyone(self):
        store = Store.objects.create(name="店舗")
        foreign_store = Store.objects.create(name="別店舗")
        local = Cast.objects.create(store=store, name="担当")
        foreign = Cast.objects.create(store=foreign_store, name="担当")
        queue = Cast.objects.create(store=store, name="フリー受付", is_booking_queue=True)
        course = Course.objects.create(store=store, name="コース", duration=60, price=100)
        for cast in (foreign, queue):
            serializer = CourseSerializer(course, data={"excluded_cast_ids": [cast.pk]}, partial=True)
            self.assertFalse(serializer.is_valid())
        serializer = CourseSerializer(course, data={"excluded_cast_ids": [local.pk]}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertFalse(serializer.save().allows_cast(local.pk))
        stale = CourseSerializer(course, data={"target_cast_ids": []}, partial=True)
        self.assertFalse(stale.is_valid())
        clear = CourseSerializer(course, data={"excluded_cast_ids": []}, partial=True)
        self.assertTrue(clear.is_valid(), clear.errors)
        self.assertTrue(clear.save().allows_cast(local.pk))
