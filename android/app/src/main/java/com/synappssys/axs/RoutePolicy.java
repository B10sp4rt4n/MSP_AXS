package com.synappssys.axs;

import java.net.URI;

/** Navigation is not authorization: each portal still validates its own session and role. */
public final class RoutePolicy {
    public static final String RESIDENT = "https://axs-services-frontend-production.up.railway.app/dashboard/residente";
    public static final String GUARD = "https://app.axs-mx.com/dashboard/guardia";
    private RoutePolicy() {}
    public static String forMode(String mode) { return "guard".equals(mode) ? GUARD : RESIDENT; }
    public static boolean allowed(String value) {
        try {
            URI uri = new URI(value);
            if (!"https".equals(uri.getScheme()) || uri.getUserInfo() != null || uri.getPort() != -1
                    || uri.getFragment() != null || !uri.normalize().equals(uri)) return false;
            String host = uri.getHost(), path = uri.getPath();
            return ("axs-services-frontend-production.up.railway.app".equals(host) || "app.axs-mx.com".equals(host))
                    && ("/dashboard".equals(path) || (path != null && path.startsWith("/dashboard/")));
        } catch (Exception invalid) { return false; }
    }
}
