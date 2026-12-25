from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    PROJECT_NAME: str = "Parts Orders API"
    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL: str
    DEBUG: bool = False

    SECRET_KEY: str                              # obligatoire, depuis l'environnement
    # ACCESS_TOKEN_EXPIRE_MINUTES: int = 720       # 12h par défaut
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30        # court désormais (le refresh prend le relais)
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30          # durée de vie du refresh token
    JWT_ALGORITHM: str = "HS256"
    CORS_ORIGINS: str = ""

    # --- Stockage objet S3 (AWS S3, Cloudflare R2, MinIO…) : photos du catalogue ---
    S3_BUCKET: str = ""
    S3_REGION: str = "us-east-1"
    S3_ENDPOINT_URL: str | None = None          # vide = AWS ; sinon R2 / MinIO / autre
    S3_PUBLIC_ENDPOINT_URL: str | None = None   # endpoint vu par le navigateur (URL signées), si différent
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_ACCESS_KEY: str | None = None
    S3_PUBLIC_BASE_URL: str | None = None       # si le bucket est public / derrière un CDN : URL directe
    S3_PRESIGN_EXPIRES: int = 3600              # durée de validité des URL signées (s)
    S3_KEY_PREFIX: str = "catalogue"

    # --- Paiement Mobile Money (agrégateur CinetPay ; Kickas accepte Wave et Orange Money) ---
    # PAYMENT_PROVIDER : "cinetpay" en production ; "simulation" (DEBUG uniquement) pour tester sans clés.
    PAYMENT_PROVIDER: str = "simulation"
    CINETPAY_API_KEY: str | None = None
    CINETPAY_SITE_ID: str | None = None
    CINETPAY_SECRET_KEY: str | None = None       # clé secrète (signature x-token des notifications)
    CINETPAY_BASE_URL: str = "https://api-checkout.cinetpay.com/v2"
    CINETPAY_CHANNELS: str = "MOBILE_MONEY"
    # URL publiques : l'agrégateur notifie l'API et renvoie le client vers le site.
    PUBLIC_API_URL: str = "http://localhost:8000"
    FRONTEND_URL: str = "http://localhost:3000"

    # --- Notifications push de l'application mobile (Firebase Cloud Messaging, API HTTP v1) ---
    # Compte de service Firebase (console Firebase → Paramètres du projet → Comptes de service →
    # « Générer une nouvelle clé privée »). Fichier JSON hors dépôt, ou son contenu dans FCM_CREDENTIALS_JSON.
    # Sans identifiants : mode « journal » (notifications seulement écrites dans les logs).
    FCM_PROJECT_ID: str | None = None
    FCM_CREDENTIALS_FILE: str | None = None
    FCM_CREDENTIALS_JSON: str | None = None
    FCM_ANDROID_CHANNEL_ID: str = "commandes"

    # Délais automatiques des commandes boutique.
    # --- Connexion par téléphone (code à usage unique) ---
    # OTP_PROVIDER : "orange" (SMS) ou "infobip" (SMS + WhatsApp) en production ; "console" ne fonctionne qu'avec
    # DEBUG=true (le code est écrit dans les journaux et renvoyé à l'application).
    OTP_PROVIDER: str = "console"
    # Orange SMS Côte d'Ivoire (developer.orange.com → My apps)
    ORANGE_SMS_CLIENT_ID: str | None = None
    ORANGE_SMS_CLIENT_SECRET: str | None = None
    ORANGE_SMS_SENDER: str | None = None         # « Kickas » une fois validé par Orange ; vide = nom par défaut du compte
    INFOBIP_BASE_URL: str | None = None          # URL propre au compte, ex. https://xxxxx.api.infobip.com
    INFOBIP_API_KEY: str | None = None
    INFOBIP_SMS_SENDER: str = "Kickas"         # expéditeur SMS enregistré auprès d'Infobip
    INFOBIP_WHATSAPP_SENDER: str | None = None   # numéro WhatsApp Business (ex. 2250700000000)
    INFOBIP_WHATSAPP_TEMPLATE: str | None = None # modèle « Authentication » approuvé par Meta
    INFOBIP_WHATSAPP_LANGUAGE: str = "fr"
    INFOBIP_WHATSAPP_COPY_BUTTON: bool = True    # le modèle a un bouton « Copier le code »
    OTP_TTL_SECONDS: int = 300            # durée de validité d'un code
    OTP_RESEND_SECONDS: int = 45          # délai avant de pouvoir redemander un code
    OTP_MAX_ATTEMPTS: int = 5             # essais par code
    OTP_MAX_PER_HOUR: int = 5             # codes envoyés par numéro et par heure
    OTP_MAX_PER_IP_HOUR: int = 20         # codes demandés par adresse IP et par heure
    OTP_SIGNUP_MINUTES: int = 15          # temps pour compléter le profil après vérification
    ORDER_PAYMENT_TIMEOUT_HOURS: int = 24   # Mobile Money non payé → commande annulée
    PICKUP_REMINDER_DAYS: int = 5           # commande prête non retirée → rappel au client
    PICKUP_EXPIRY_DAYS: int = 7             # commande prête non retirée (non payée) → annulée
    RETURN_WINDOW_DAYS: int = 7             # retour possible N jours après la livraison / le retrait
    ORDER_SWEEP_INTERVAL_SECONDS: int = 600 # fréquence de la vérification

    @property
    def async_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url


settings = Settings()