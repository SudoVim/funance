from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("funds", "0031_shoppinglistcheck"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfolioversion",
            name="committed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
