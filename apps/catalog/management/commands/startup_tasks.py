"""Tugas perawatan yang dijalankan gunicorn di proses terpisah setiap kali server menyala."""

from contextlib import suppress
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

FIXTURE = settings.BASE_DIR / "data/fixtures/catalog_seed.json"


class Command(BaseCommand):
    """Command startup_tasks: impor katalog bila fixture berubah, lalu bersihkan data kedaluwarsa."""

    help = "Import the catalog when the fixture changed, then remove expired sessions and previews."
    requires_system_checks = []  # hemat waktu dan memori; pemeriksaan sudah dilakukan `migrate`

    # shortcut: pembersihan hanya jalan saat server menyala (tiap deploy); pakai penjadwal bila
    # server pernah menyala berbulan-bulan tanpa deploy.
    tasks = (
        ("import_catalog", [str(FIXTURE), "--sync-generated-relations", "--if-changed"]),
        ("clearsessions", []),
        ("cleanup_previews", []),
    )

    def handle(self, *args, **options):
        """Kegagalan satu tugas dicatat di log dan tidak menghentikan tugas lain."""
        # Bila memori wadah habis, Linux harus mematikan proses ini, bukan server yang melayani orang.
        with suppress(OSError):
            Path("/proc/self/oom_score_adj").write_text("1000")
        for name, arguments in self.tasks:
            try:
                call_command(name, *arguments, stdout=self.stdout, stderr=self.stderr)
            except Exception as exc:
                self.stderr.write(f"startup_tasks: {name} GAGAL: {type(exc).__name__}: {exc}")
            else:
                self.stdout.write(f"startup_tasks: {name} selesai.")
