from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("tracker", "0013_chatmessage_attachment_name_chatmessage_is_deleted"),
    ]

    operations = [
        migrations.AddField(
            model_name="cashlydocument",
            name="chat_message",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="attachments",
                to="tracker.chatmessage",
            ),
        ),
        migrations.AddField(
            model_name="cashlydocument",
            name="sha256",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
    ]
