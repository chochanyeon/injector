package demo.parcel;

public final class Pricing {
    private Pricing() {}

    public static int totalCents(int carrierCents, int packages) {
        if (carrierCents < 0 || packages < 1 || packages > 20) {
            throw new IllegalArgumentException("Invalid carrier price or package count");
        }
        return carrierCents + (packages >= 3 ? 200 : 0);
    }
}
