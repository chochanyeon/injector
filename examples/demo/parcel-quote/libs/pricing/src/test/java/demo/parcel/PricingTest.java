package demo.parcel;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class PricingTest {
    @Test
    void includesHandlingAtThreshold() {
        assertEquals(1400, Pricing.totalCents(1200, 3), "add the handling fee at three packages");
    }

    @Test
    void omitsHandlingBelowThreshold() {
        assertEquals(1200, Pricing.totalCents(1200, 2));
    }

    @Test
    void rejectsInvalidInputs() {
        assertThrows(IllegalArgumentException.class, () -> Pricing.totalCents(-1, 3));
        assertThrows(IllegalArgumentException.class, () -> Pricing.totalCents(1200, 0));
        assertThrows(IllegalArgumentException.class, () -> Pricing.totalCents(1200, 21));
    }
}
