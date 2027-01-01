// PC-2.4, the JetBrains side of scripts/bench/editor_first_token.py, run with `java editor_first_token_jetbrains.java`.
//
// The plugin cannot be built here (no IntelliJ Platform SDK), so this program does what its send path does with the
// same JDK classes (integrations/jetbrains-carlegid: core/CarlEgidProject.kt runTurn, engine/EngineClient.kt): one
// HttpClient per engine address (HTTP/1.1, connect timeout 5 s, the local authority trusted), the editor context
// POSTed first (context "always" = shareContext(force = true), the plugin before and after PC-2.4; "changed" = only a
// context that differs from the last one sent less than 60 s ago, an experiment), the chat id kept, then POST /api/chat
// read with BodyHandlers.ofInputStream through an InputStreamReader in 8192-character reads and split into events.
// Not run: the EDT hops (invokeLater per event), the context collection on the EDT, the Swing render (simulated by the
// Python side from the event times printed here).
//
//   java editor_first_token_jetbrains.java ENGINE_URL CA_FILE RUNS PAUSE_MS always|changed WORK_DIR
//
// One JSON line per send: {"run", "t_send", "events": [[time, type], ...]} (seconds since the epoch).

import java.io.ByteArrayInputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;

public class EditorFirstTokenJetBrains {
    private static final Pattern TYPE = Pattern.compile("\"type\":\\s*\"([^\"]+)\"");
    private static final long CONTEXT_REFRESH_MS = 60_000L;

    static double now() {
        Instant moment = Instant.now();
        return moment.getEpochSecond() + moment.getNano() / 1e9;
    }

    static SSLContext trusting(String caFile) throws Exception {
        if (caFile.isEmpty()) return SSLContext.getDefault();
        KeyStore store = KeyStore.getInstance(KeyStore.getDefaultType());
        store.load(null, null);
        byte[] pem = Files.readAllBytes(Path.of(caFile));
        store.setCertificateEntry("carlegid", CertificateFactory.getInstance("X.509")
            .generateCertificate(new ByteArrayInputStream(pem)));
        TrustManagerFactory factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        factory.init(store);
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, factory.getTrustManagers(), null);
        return context;
    }

    static HttpRequest post(String base, String path, String body) {
        return HttpRequest.newBuilder(URI.create(base + path))
            .header("Content-Type", "application/json")
            .header("Accept", "application/json, text/event-stream")
            .POST(HttpRequest.BodyPublishers.ofString(body)).build();
    }

    public static void main(String[] args) throws Exception {
        String base = args[0];
        int runs = Integer.parseInt(args[2]);
        long pause = Long.parseLong(args[3]);
        boolean always = args[4].equals("always");
        HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5)).followRedirects(HttpClient.Redirect.NEVER)
            .sslContext(trusting(args[1])).build();
        String context = "{\"workspace\":\"" + args[5] + "\",\"open_files\":[],\"diagnostics\":[],\"editor\":\"IDEA\"}";
        String lastContext = "";
        long lastContextAt = 0;
        for (int run = 0; run < runs; run++) {
            Thread.sleep(pause);
            double sent = now();
            long wall = System.currentTimeMillis();
            if (always || !context.equals(lastContext) || wall - lastContextAt >= CONTEXT_REFRESH_MS) {
                http.send(post(base, "/api/editor/context", context), HttpResponse.BodyHandlers.ofString());
                lastContext = context;
                lastContextAt = wall;
            }
            String body = "{\"conversation_id\":\"c1\",\"message\":\"hello " + run + "\",\"model\":null}";
            HttpResponse<java.io.InputStream> response = http.send(post(base, "/api/chat", body),
                HttpResponse.BodyHandlers.ofInputStream());
            List<String> events = new ArrayList<>();
            StringBuilder buffer = new StringBuilder();
            try (InputStreamReader reader = new InputStreamReader(response.body(), StandardCharsets.UTF_8)) {
                char[] chunk = new char[8192];
                int read;
                while ((read = reader.read(chunk)) >= 0) {
                    buffer.append(chunk, 0, read);
                    int separator;
                    while ((separator = buffer.indexOf("\n\n")) >= 0) {
                        Matcher type = TYPE.matcher(buffer.substring(0, separator));
                        buffer.delete(0, separator + 2);
                        if (type.find()) events.add("[" + now() + ",\"" + type.group(1) + "\"]");
                    }
                }
            }
            System.out.println("{\"run\":" + run + ",\"t_send\":" + sent + ",\"events\":[" + String.join(",", events)
                + "]}");
        }
    }
}
