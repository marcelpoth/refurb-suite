"""Runtime configuration. Every value can be set through the environment or a .env file."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REFURB_", env_file=".env", extra="ignore")

    # Storage
    database_url: str = "sqlite:///./data/refurb.db"
    data_dir: Path = Path("./data")

    # Identity shown on labels, certificates and in Windows "Settings > About"
    company_name: str = "Yardlo AB"
    support_url: str = "https://yardlo.se"
    base_url: str = "http://refurb.lan:8000"  # the portal on the bench LAN
    # Where a customer's phone reaches the public report page (/r/<token>) that the label's QR code opens. Leave empty
    # to use base_url (LAN only). Expose ONLY /r/ and /static/ through your reverse proxy: the portal has no login.
    public_base_url: str = ""
    asset_prefix: str = "YL"
    # Printed on ShredOS wipe certificates ("Organisation Performing The Disk Erasure"); customer block stays empty unless set
    company_address: str = ""
    warranty_text: str = ""          # one line on the customer datasheet, e.g. "12 månader"; empty hides the row
    company_contact: str = ""
    company_phone: str = ""
    operator_name: str = ""          # "Technician/Operator ID" on the certificate
    customer_name: str = ""
    customer_address: str = ""
    customer_contact: str = ""
    customer_phone: str = ""
    # Local time for certificates and logs on the bench: IANA name for display, POSIX rule for machines without tzdata
    report_language: str = "sv"      # condition report PDF: sv or en
    timezone: str = "Europe/Stockholm"
    posix_tz: str = "CET-1CEST,M3.5.0,M10.5.0/3"

    # Emissions avoided by reuse, shown on the public report: kg CO2e to make a new device and to refurbish one.
    # Defaults are the Cranfield University study average for laptops; put a manufacturer's product carbon footprint here if you have one.
    co2e_new_device_kg: int = 331
    co2e_refurbished_device_kg: int = 21
    co2e_source: str = "Cranfield University, study of remanufactured laptops"

    # Shared secret the bench agents send as X-Agent-Token. Empty = no check (trusted LAN only).
    agent_token: str = ""

    # Grading thresholds (battery health in percent of design capacity)
    battery_grade_a: int = 85
    battery_grade_b: int = 70
    battery_grade_c: int = 50
    ssd_wear_fail_percent: int = 90

    # Medusa (webshop) export. Leave empty to disable.
    medusa_url: str = ""
    medusa_api_key: str = ""
    medusa_sales_channel_id: str = ""
    medusa_currency: str = "sek"

    # Windows deployment defaults handed to WinPE
    windows_default_edition: str = "Home"
    windows_locale: str = "sv-SE"
    windows_timezone: str = "W. Europe Standard Time"

    # How often the incoming folder (FTP / USB drop) is scanned, in seconds. 0 disables.
    incoming_scan_interval: int = 30

    @property
    def report_base_url(self) -> str:
        return (self.public_base_url or self.base_url).rstrip("/")

    @property
    def incoming_dir(self) -> Path:
        return self.data_dir / "incoming"

    @property
    def certificates_dir(self) -> Path:
        return self.data_dir / "certificates"

    @property
    def photos_dir(self) -> Path:
        return self.data_dir / "photos"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "incoming-processed"


settings = Settings()
for _d in (settings.data_dir, settings.incoming_dir, settings.certificates_dir, settings.photos_dir, settings.processed_dir):
    _d.mkdir(parents=True, exist_ok=True)
