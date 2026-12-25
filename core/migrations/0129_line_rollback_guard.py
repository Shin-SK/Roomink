"""Keep a fail-closed compatibility column for binaries predating individual LINE controls.

Rollback is an application rollback. Keep this migration and the invitation/close tables.
The old binary cannot distinguish operations and individual notifications.
"""
from django.db import migrations, models


def limit_wait(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("SET LOCAL lock_timeout = '5s'")


def install(apps, editor):
    pg = editor.connection.vendor == "postgresql"
    editor.execute("ALTER TABLE core_store ADD COLUMN line_connection_enabled boolean")
    editor.execute("""
        UPDATE core_store SET line_connection_enabled = line_is_enabled,
                              line_is_enabled = line_is_enabled AND cast_line_enabled
    """)
    if pg:
        editor.execute("ALTER TABLE core_store ALTER COLUMN line_connection_enabled SET NOT NULL")
        editor.execute("""
            CREATE FUNCTION roomink_line_compat() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    NEW.line_connection_enabled := COALESCE(NEW.line_connection_enabled, NEW.line_is_enabled, false);
                ELSIF NEW.line_is_enabled IS DISTINCT FROM OLD.line_is_enabled
                    AND NEW.line_connection_enabled = OLD.line_connection_enabled
                    AND OLD.cast_line_enabled AND NEW.cast_line_enabled THEN
                    NEW.line_connection_enabled := NEW.line_is_enabled;
                END IF;
                NEW.line_is_enabled := NEW.line_connection_enabled AND NEW.cast_line_enabled;
                RETURN NEW;
            END;
            $$
        """)
        editor.execute("""
            CREATE TRIGGER roomink_line_compat BEFORE INSERT OR UPDATE ON core_store
            FOR EACH ROW EXECUTE FUNCTION roomink_line_compat()
        """)
    elif editor.connection.vendor == "sqlite":
        # SQLite cannot assign NEW fields in BEFORE triggers. The old column
        # has a database default for inserts made by the new ORM.
        for event in ("INSERT", "UPDATE"):
            editor.execute(f"""
                CREATE TRIGGER roomink_line_compat_{event} AFTER {event} ON core_store
                WHEN NEW.line_connection_enabled IS NULL OR
                     NEW.line_is_enabled != (NEW.line_connection_enabled AND NEW.cast_line_enabled)
                BEGIN
                    UPDATE core_store SET
                        line_connection_enabled = COALESCE(NEW.line_connection_enabled, NEW.line_is_enabled),
                        line_is_enabled = COALESCE(NEW.line_connection_enabled, NEW.line_is_enabled) AND NEW.cast_line_enabled
                    WHERE id = NEW.id;
                END
            """)
    else:
        raise RuntimeError("Unsupported Roomink database")


def uninstall(apps, editor):
    # Never discard a protected connection when reversing a disposable schema.
    if apps.get_model("core", "Store").objects.using(editor.connection.alias).filter(cast_line_enabled=False).exists():
        raise RuntimeError("Keep 0129 installed while individual LINE is paused.")
    if editor.connection.vendor == "postgresql":
        editor.execute("DROP TRIGGER roomink_line_compat ON core_store")
        editor.execute("DROP FUNCTION roomink_line_compat()")
    else:
        for event in ("INSERT", "UPDATE"):
            editor.execute(f"DROP TRIGGER roomink_line_compat_{event}")
    editor.execute("ALTER TABLE core_store DROP COLUMN line_connection_enabled")


class Migration(migrations.Migration):
    dependencies = [("core", "0128_evaluation_close")]
    operations = [
        migrations.RunPython(limit_wait, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="store", name="line_is_enabled",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.RunPython(install, uninstall),
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AlterField(
                model_name="store", name="line_is_enabled",
                field=models.BooleanField(default=False, db_column="line_connection_enabled"),
            ),
        ]),
    ]
