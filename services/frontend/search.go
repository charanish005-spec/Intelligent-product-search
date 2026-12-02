// Copyright 2026 Intelligent Product Search team.
// Added to Online Boutique's frontend (Apache License 2.0): a search box in the
// header and a /search page. It calls ProductCatalogService.SearchProducts over
// gRPC, the same interface the rest of the shop uses. The strangler facade behind
// that service decides whether v1 (keyword) or v2 (AI agent) answers; the shop
// cannot tell which one did.

package main

import (
	"context"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/pkg/errors"
	"github.com/sirupsen/logrus"
	"google.golang.org/grpc/metadata"

	pb "github.com/GoogleCloudPlatform/microservices-demo/src/frontend/genproto"
)

// searchEnabled shows the search box (ENABLE_SEARCH=true).
var searchEnabled = "true" == strings.ToLower(os.Getenv("ENABLE_SEARCH"))

const maxSearchResults = 12

func (fe *frontendServer) searchHandler(w http.ResponseWriter, r *http.Request) {
	log := r.Context().Value(ctxKeyLog{}).(logrus.FieldLogger)
	q := strings.TrimSpace(r.URL.Query().Get("q"))
	if q == "" || !searchEnabled {
		http.Redirect(w, r, baseUrl+"/", http.StatusFound)
		return
	}
	if len(q) > 300 {
		q = q[:300]
	}
	log.WithField("query", q).Info("search")

	currencies, err := fe.getCurrencies(r.Context())
	if err != nil {
		renderHTTPError(log, r, w, errors.Wrap(err, "could not retrieve currencies"), http.StatusInternalServerError)
		return
	}
	cart, err := fe.getCart(r.Context(), sessionID(r))
	if err != nil {
		renderHTTPError(log, r, w, errors.Wrap(err, "could not retrieve cart"), http.StatusInternalServerError)
		return
	}

	// The session id lets the facade keep each shopper on one version during the canary.
	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	ctx = metadata.AppendToOutgoingContext(ctx, "x-session-id", sessionID(r))
	resp, err := pb.NewProductCatalogServiceClient(fe.productCatalogSvcConn).
		SearchProducts(ctx, &pb.SearchProductsRequest{Query: q})
	if err != nil {
		renderHTTPError(log, r, w, errors.Wrap(err, "search failed"), http.StatusBadGateway)
		return
	}

	type productView struct {
		Item  *pb.Product
		Price *pb.Money
	}
	results := resp.GetResults()
	if len(results) > maxSearchResults {
		results = results[:maxSearchResults]
	}
	ps := make([]productView, 0, len(results))
	for _, p := range results {
		price, err := fe.convertCurrency(r.Context(), p.GetPriceUsd(), currentCurrency(r))
		if err != nil {
			renderHTTPError(log, r, w, errors.Wrapf(err, "failed to do currency conversion for product %s", p.GetId()), http.StatusInternalServerError)
			return
		}
		ps = append(ps, productView{p, price})
	}

	if err := templates.ExecuteTemplate(w, "search", injectCommonTemplateData(r, map[string]interface{}{
		"show_currency": true,
		"currencies":    currencies,
		"cart_size":     cartSize(cart),
		"query":         q,
		"products":      ps,
	})); err != nil {
		log.Error(err)
	}
}
