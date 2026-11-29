package ports

import (
	"errors"
	"log/slog"
	"net/http"

	"github.com/chn-benmat/yuemnoi_app/backend/internal/domain"
	"github.com/gofiber/fiber/v3"
)

type pickupLocationRequest struct {
	ShareID   string   `json:"share_id" validate:"required,len=32,hexadecimal"`
	Latitude  *float64 `json:"latitude" validate:"omitempty,gte=-90,lte=90"`
	Longitude *float64 `json:"longitude" validate:"omitempty,gte=-180,lte=180"`
}

func (h *RentalHandler) PickupLocation(c fiber.Ctx) error {
	c.Set("Cache-Control", "private, no-store")
	actor, ok := authenticatedUserID(c, h.tokenVerifier)
	if !ok {
		return nil
	}
	bookingID, ok := parseRentalID(c)
	if !ok {
		return nil
	}
	repo, ok := h.rentalRepository.(domain.RentalPickupLocationRepository)
	if !ok {
		return c.Status(http.StatusServiceUnavailable).JSON(fiber.Map{"error": "ระบบแชร์ตำแหน่งยังไม่พร้อมใช้งาน"})
	}

	var update *domain.RentalPickupLocationUpdate
	if c.Method() == http.MethodPut {
		var req pickupLocationRequest
		if err := c.Bind().JSON(&req); err != nil || (req.Latitude == nil) != (req.Longitude == nil) {
			return c.Status(http.StatusBadRequest).JSON(fiber.Map{"error": "ข้อมูลตำแหน่งไม่ถูกต้อง"})
		}
		update = &domain.RentalPickupLocationUpdate{ShareID: req.ShareID, Latitude: req.Latitude, Longitude: req.Longitude}
	}

	peer, err := repo.RentalPickupLocation(c.Context(), actor, bookingID, update)
	if err != nil {
		switch {
		case errors.Is(err, domain.ErrRentalNotFound), errors.Is(err, domain.ErrRentalForbidden),
			errors.Is(err, domain.ErrRentalStatusTransition), errors.Is(err, domain.ErrInvalidRental):
			return writeRentalStatusError(c, err)
		default:
			slog.Error("อ่านหรืออัปเดตตำแหน่งนัดรับไม่สำเร็จ", "booking_id", bookingID)
			return c.Status(http.StatusInternalServerError).JSON(fiber.Map{"error": "โหลดตำแหน่งนัดรับไม่สำเร็จ"})
		}
	}
	return c.JSON(fiber.Map{"peer": peer})
}
