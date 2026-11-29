package supabase

import (
	"context"

	"github.com/chn-benmat/yuemnoi_app/backend/internal/domain"
)

func (r *supabaseRentalRepository) RentalPickupLocation(ctx context.Context, actor string, id int64, update *domain.RentalPickupLocationUpdate) (*domain.RentalPickupLocation, error) {
	params := map[string]any{"p_actor": actor, "p_booking": id}
	if update != nil {
		params["p_share_id"] = update.ShareID
		params["p_latitude"] = update.Latitude
		params["p_longitude"] = update.Longitude
	}
	var result struct {
		Peer *domain.RentalPickupLocation `json:"peer"`
	}
	if err := r.client.DB.Rpc("rental_pickup_live_location", params).ExecuteWithContext(ctx, &result); err != nil {
		return nil, rentalLifecycleError(err)
	}
	return result.Peer, nil
}
