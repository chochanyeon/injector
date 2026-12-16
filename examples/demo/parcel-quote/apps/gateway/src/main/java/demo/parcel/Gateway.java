package demo.parcel;

import java.util.Map;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.server.ResponseStatusException;

@SpringBootApplication
@RestController
public class Gateway {
    private final RestClient client;
    private final String tokenUrl;
    private final String carrierUrl;
    private final String region;

    public Gateway(@Value("${PARCEL_TOKEN_URL}") String tokenUrl,
                   @Value("${parcel.carrier-url}") String carrierUrl,
                   @Value("${parcel.region:demo}") String region) {
        var requests = new SimpleClientHttpRequestFactory();
        requests.setConnectTimeout(2000);
        requests.setReadTimeout(2000);
        this.client = RestClient.builder().requestFactory(requests).build();
        this.tokenUrl = tokenUrl;
        this.carrierUrl = carrierUrl;
        this.region = region;
    }

    public static void main(String[] args) {
        SpringApplication.run(Gateway.class, args);
    }

    @GetMapping("/health")
    Map<String, String> health() {
        return Map.of("status", "ready");
    }

    @GetMapping("/quote")
    Quote quote(@RequestParam("zone") String zone, @RequestParam("packages") int packages) {
        if (!(zone.equals("local") || zone.equals("regional")) || packages < 1 || packages > 20) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid zone or package count");
        }
        try {
            var token = client.post().uri(tokenUrl + "/token")
                    .contentType(MediaType.APPLICATION_FORM_URLENCODED).body("grant_type=client_credentials")
                    .retrieve().body(DemoToken.class);
            if (token == null || token.access_token() == null) {
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Token fixture returned no token");
            }
            var rate = client.get().uri(carrierUrl + "/rates/{zone}", zone)
                    .headers(headers -> headers.setBearerAuth(token.access_token())).retrieve().body(CarrierRate.class);
            if (rate == null || rate.baseCents() < 0) {
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Carrier fixture returned no usable rate");
            }
            return new Quote(zone, packages, Pricing.totalCents(rate.baseCents(), packages), region);
        } catch (RestClientException failure) {
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Quote dependency failed", failure);
        }
    }

    record DemoToken(String access_token) {}
    record CarrierRate(int baseCents) {}
    record Quote(String zone, int packages, int totalCents, String region) {}
}
