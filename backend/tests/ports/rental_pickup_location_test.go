package ports_test

import (
	"context"
	"io"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/chn-benmat/yuemnoi_app/backend/internal/domain"
	"github.com/chn-benmat/yuemnoi_app/backend/internal/ports"
)

type pickupLocationRepository struct {
	domain.RentalRepository
	update *domain.RentalPickupLocationUpdate
	calls  int
}

func (r *pickupLocationRepository) RentalPickupLocation(_ context.Context, actor string, id int64, update *domain.RentalPickupLocationUpdate) (*domain.RentalPickupLocation, error) {
	r.calls++
	r.update = update
	if actor != "renter" || id != 25 {
		return nil, domain.ErrRentalForbidden
	}
	return &domain.RentalPickupLocation{Latitude: 13.75, Longitude: 100.5, RemainingMilliseconds: 12000}, nil
}

func TestRentalPickupLocationUsesVerifiedActorAndValidatesCoordinates(t *testing.T) {
	const shareID = "2bdadf086c384a70a1b71460f829459a"
	repo := &pickupLocationRepository{}
	app := ports.NewHTTPApp()
	defer app.Shutdown()
	handler := ports.NewRentalHandler(repo, rentalConfirmationVerifier{}).PickupLocation
	app.Get("/rentals/:id/pickup-location", handler)
	app.Put("/rentals/:id/pickup-location", handler)

	for _, tc := range []struct {
		name, method, id, token, body string
		status, calls                 int
	}{
		{name: "anonymous", method: "GET", id: "25", status: 401},
		{name: "other booking", method: "GET", id: "26", token: "renter-token", status: 403, calls: 1},
		{name: "read peer", method: "GET", id: "25", token: "renter-token", status: 200, calls: 1},
		{name: "partial", method: "PUT", id: "25", token: "renter-token", body: `{"share_id":"` + shareID + `","latitude":0}`, status: 400},
		{name: "range", method: "PUT", id: "25", token: "renter-token", body: `{"share_id":"` + shareID + `","latitude":91,"longitude":100}`, status: 400},
		{name: "publish", method: "PUT", id: "25", token: "renter-token", body: `{"share_id":"` + shareID + `","latitude":0,"longitude":100,"user_id":"owner"}`, status: 200, calls: 1},
		{name: "stop", method: "PUT", id: "25", token: "renter-token", body: `{"share_id":"` + shareID + `"}`, status: 200, calls: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			before := repo.calls
			request := httptest.NewRequest(tc.method, "/rentals/"+tc.id+"/pickup-location", strings.NewReader(tc.body))
			request.Header.Set("Content-Type", "application/json")
			if tc.token != "" {
				request.Header.Set("Authorization", "Bearer "+tc.token)
			}
			response, err := app.Test(request)
			if err != nil {
				t.Fatal(err)
			}
			defer response.Body.Close()
			body, err := io.ReadAll(response.Body)
			if err != nil || response.StatusCode != tc.status || repo.calls-before != tc.calls {
				t.Fatalf("status=%d calls=%d body=%s err=%v", response.StatusCode, repo.calls-before, body, err)
			}
			if tc.status == 200 && (response.Header.Get("Cache-Control") != "private, no-store" || !strings.Contains(string(body), `"remaining_ms":12000`)) {
				t.Fatalf("headers=%v body=%s", response.Header, body)
			}
			if tc.name == "publish" && (repo.update.ShareID != shareID || *repo.update.Latitude != 0 || *repo.update.Longitude != 100) {
				t.Fatalf("unexpected published location: %+v", repo.update)
			}
			if tc.name == "stop" && (repo.update.ShareID != shareID || repo.update.Latitude != nil || repo.update.Longitude != nil) {
				t.Fatalf("unexpected stop request: %+v", repo.update)
			}
		})
	}
}
