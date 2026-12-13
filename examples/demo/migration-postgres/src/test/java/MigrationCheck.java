import com.fasterxml.jackson.databind.ObjectMapper;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertTrue;

class MigrationCheck {
    @Test
    @EnabledIfEnvironmentVariable(named = "VERIFIER_MIGRATION_PHASE", matches = ".+")
    void checkPhase() throws Exception {
        String phase = System.getenv("VERIFIER_MIGRATION_PHASE");
        String url = System.getenv("VERIFIER_DATABASE_URL");
        String user = System.getenv("VERIFIER_DATABASE_USER");
        String password = System.getenv("VERIFIER_DATABASE_PASSWORD");
        var flyway = Flyway.configure().dataSource(url, user, password).load();
        if (phase.equals("baseline") || phase.equals("upgrade")) {
            flyway.migrate();
            try (var db = DriverManager.getConnection(url, user, password)) {
                if (phase.equals("baseline")) {
                    try (var sql = db.createStatement()) {
                        sql.executeUpdate("INSERT INTO customers VALUES (1, NULL), (2, 'same'), (3, 'same'), (4, '123456789012')");
                    }
                }
                var summary = Map.of("version", flyway.info().current().getVersion().getVersion(),
                        "rows", Map.of("customers", count(db, "SELECT count(*) FROM customers")),
                        "invariants", Map.of("nullable", count(db, "SELECT count(*) FROM customers WHERE nickname IS NULL") == 1,
                                "duplicate", count(db, "SELECT count(*) FROM customers WHERE nickname = 'same'") == 2,
                                "boundary", count(db, "SELECT count(*) FROM customers WHERE length(nickname) = 12") == 1));
                Path output = Path.of("build/migration-state.json");
                Files.createDirectories(output.getParent());
                new ObjectMapper().writeValue(output.toFile(), summary);
            }
        } else {
            try (var db = DriverManager.getConnection(url, user, password);
                 var sql = db.createStatement(); var rows = sql.executeQuery(Client.read())) {
                assertTrue(rows.next(), "the client can read its customer projection");
            }
        }
    }

    private static int count(Connection db, String query) throws SQLException {
        try (var statement = db.createStatement(); var rows = statement.executeQuery(query)) {
            rows.next();
            return rows.getInt(1);
        }
    }
}
