from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('applications', '0013_retentionexecutionlog_datasubjectrequest'),
    ]

    operations = [
        migrations.AddField(
            model_name='serviceapplication',
            name='data_use_authorization_hash',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='serviceapplication',
            name='data_use_legal_basis',
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
    ]
