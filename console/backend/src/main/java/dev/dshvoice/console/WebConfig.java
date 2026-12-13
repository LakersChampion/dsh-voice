package dev.dshvoice.console;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Duration;

import org.springframework.context.annotation.Configuration;
import org.springframework.http.CacheControl;
import org.springframework.web.servlet.config.annotation.CorsRegistry;
import org.springframework.web.servlet.config.annotation.ResourceHandlerRegistry;
import org.springframework.web.servlet.config.annotation.ViewControllerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/** Serves the built Vue app straight from {@code console/frontend/dist}. */
@Configuration
public class WebConfig implements WebMvcConfigurer {

    private Path dist() {
        Path cursor = Paths.get("").toAbsolutePath().normalize();
        for (int depth = 0; depth < 6 && cursor != null; depth++) {
            Path candidate = cursor.resolve("console").resolve("frontend").resolve("dist");
            if (Files.isDirectory(candidate)) {
                return candidate;
            }
            cursor = cursor.getParent();
        }
        return Paths.get("console", "frontend", "dist").toAbsolutePath().normalize();
    }

    @Override
    public void addResourceHandlers(ResourceHandlerRegistry registry) {
        String location = dist().toUri().toString();
        // index.html must never be cached: it names the hashed bundles, and a
        // stale copy silently keeps the browser on an old build.
        registry.addResourceHandler("/index.html")
                .addResourceLocations(location)
                .setCacheControl(CacheControl.noStore());
        registry.addResourceHandler("/assets/**")
                .addResourceLocations(location + "assets/")
                .setCacheControl(CacheControl.maxAge(Duration.ofDays(30)).cachePublic());
    }

    @Override
    public void addViewControllers(ViewControllerRegistry registry) {
        registry.addViewController("/").setViewName("forward:/index.html");
    }

    @Override
    public void addCorsMappings(CorsRegistry registry) {
        registry.addMapping("/api/**").allowedOrigins("http://127.0.0.1:5173", "http://localhost:5173");
    }
}
