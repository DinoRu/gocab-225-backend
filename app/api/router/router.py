from fastapi import APIRouter, Depends

from app.api.auth_deps import forbid_client

from app.api.v1 import (
    vehicle_brand, vehicle_model, parts, 
    supplier, 
    purchase_order, 
    statistics,
    dashboard,
    export,
    payment_request,
    inventory,
    purchase_request,
    auth,
    user,
    supply_request,
    sales,
    center_request,
    tariff,
    catalogue,
    shop,
    messaging,
    account,
    vehicle_media,
    payments,
    marketplace,
    product_reviews,
    returns,
    devices,
    notifications,
    vin_patterns,
    search_synonyms,
    shop_statuses,
    shop_videos,
    watch,
)

api_router = APIRouter()
api_router.include_router(auth.router)

# Modules internes : interdits aux comptes « client » (boutique).
_internal = [Depends(forbid_client)]
for module in (
    vehicle_brand, vehicle_model, parts, supplier, purchase_order, statistics, dashboard,
    export, payment_request, inventory, purchase_request, user, supply_request, sales,
    center_request, tariff, vin_patterns, search_synonyms,
):
    api_router.include_router(module.router, dependencies=_internal)

# Catalogue (admin ; images publiques) et boutique (clients + admin)
api_router.include_router(catalogue.router)
api_router.include_router(shop.router)
api_router.include_router(shop.admin_router)
api_router.include_router(messaging.router)
api_router.include_router(messaging.order_router)
api_router.include_router(messaging.admin_router)
api_router.include_router(account.router)
api_router.include_router(account.media_router)
api_router.include_router(vehicle_media.router)
api_router.include_router(vehicle_media.media_router)
api_router.include_router(payments.router)
api_router.include_router(payments.public_router)
api_router.include_router(payments.admin_router)
api_router.include_router(marketplace.router)
api_router.include_router(product_reviews.router)
api_router.include_router(product_reviews.admin_router)
api_router.include_router(returns.router)
api_router.include_router(returns.admin_router)
api_router.include_router(devices.router)
api_router.include_router(notifications.router)
api_router.include_router(shop_statuses.router)
api_router.include_router(shop_statuses.shop_router)
api_router.include_router(shop_videos.router)
api_router.include_router(shop_videos.shop_router)
api_router.include_router(watch.router)
api_router.include_router(watch.admin_router)
