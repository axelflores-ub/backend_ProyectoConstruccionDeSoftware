# Baja lógica de Producto y Rubro: se agrega "activo" (default=True) para que
# el DELETE deje de borrar físicamente la fila. No modifica migraciones
# anteriores ni toca datos existentes más allá de fijarles este default.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("scm", "0003_producto_precio_default"),
    ]

    operations = [
        migrations.AddField(
            model_name="rubro",
            name="activo",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="producto",
            name="activo",
            field=models.BooleanField(default=True),
        ),
    ]
