import java.util.List;

final class CouponCart {
    static int applications(List<Integer> actions) {
        return actions.contains(1) ? 1 : 0;
    }
}
