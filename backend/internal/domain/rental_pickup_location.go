package domain

import "context"

type RentalPickupLocation struct {
	Latitude              float64 `json:"latitude"`
	Longitude             float64 `json:"longitude"`
	IsOwner               bool    `json:"is_owner"`
	RemainingMilliseconds int     `json:"remaining_ms"`
}

type RentalPickupLocationUpdate struct {
	ShareID   string
	Latitude  *float64
	Longitude *float64
}

type RentalPickupLocationRepository interface {
	RentalPickupLocation(ctx context.Context, actor string, bookingID int64, update *RentalPickupLocationUpdate) (*RentalPickupLocation, error)
}
