import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import net.jqwik.api.Arbitraries;
import net.jqwik.api.Arbitrary;
import net.jqwik.api.ForAll;
import net.jqwik.api.GenerationMode;
import net.jqwik.api.Property;
import net.jqwik.api.Provide;
import net.jqwik.api.lifecycle.AddLifecycleHook;
import net.jqwik.api.lifecycle.AroundPropertyHook;
import net.jqwik.api.lifecycle.PropertyExecutionResult;
import net.jqwik.api.lifecycle.PropertyExecutor;
import net.jqwik.api.lifecycle.PropertyLifecycleContext;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

public class CouponProperty {
    private static final ObjectMapper JSON = new ObjectMapper();

    @Property(tries = 128, seed = "424242", generation = GenerationMode.RANDOMIZED)
    @AddLifecycleHook(Capture.class)
    void applyOnce(@ForAll("actions") List<Integer> actions) {
        check(actions);
    }

    @Provide
    Arbitrary<List<Integer>> actions() {
        return Arbitraries.integers().between(0, 1).list().ofMaxSize(12);
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "VERIFIER_COUNTEREXAMPLE", matches = ".+")
    void replay() throws IOException {
        var artifact = JSON.readTree(Path.of(System.getenv("VERIFIER_COUNTEREXAMPLE")).toFile());
        List<Integer> actions = JSON.convertValue(artifact.get("input"), new TypeReference<>() {});
        check(actions);
    }

    private void check(List<Integer> actions) {
        assertEquals(actions.contains(1) ? 1 : 0, CouponCart.applications(actions), "coupon-applied-twice");
    }

    public static class Capture implements AroundPropertyHook {
        @Override
        public PropertyExecutionResult aroundProperty(PropertyLifecycleContext context, PropertyExecutor property)
                throws Throwable {
            var result = property.execute();
            if (result.falsifiedParameters().isPresent() && result.seed().isPresent()) {
                Path output = Path.of("build/counterexample.json");
                Files.createDirectories(output.getParent());
                JSON.writeValue(output.toFile(), Map.of("property", "CouponProperty#applyOnce",
                        "seed", result.seed().orElseThrow(), "tool", "jqwik",
                        "version", System.getProperty("example.jqwik.version"),
                        "input", result.falsifiedParameters().orElseThrow().get(0)));
            }
            return result;
        }
    }
}
