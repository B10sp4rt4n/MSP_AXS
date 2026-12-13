package com.synappssys.axs;
import org.junit.Test;
import static org.junit.Assert.*;
public class RoutePolicyTest {
    @Test public void roleRoutesKeepTheirOperationalIdentity() {
        assertEquals("https://app.axs-mx.com/dashboard/guardia",RoutePolicy.forMode("guard"));
        assertEquals(RoutePolicy.RESIDENT,RoutePolicy.forMode("resident"));
        assertEquals(RoutePolicy.RESIDENT,RoutePolicy.forMode("administrator"));
    }
    @Test public void acceptsOnlyOwnedHttpsDashboardLinks() {
        assertTrue(RoutePolicy.allowed(RoutePolicy.RESIDENT+"?vista=movimientos&visita=VIS-123"));
        assertTrue(RoutePolicy.allowed(RoutePolicy.GUARD));
        for (String url : new String[]{"http://app.axs-mx.com/dashboard", "https://attacker.test/dashboard",
            "https://app.axs-mx.com.attacker.test/dashboard", "https://user@app.axs-mx.com/dashboard",
            "https://app.axs-mx.com:8443/dashboard", "javascript:alert(1)",
            "https://app.axs-mx.com/dashboardevil", "https://app.axs-mx.com/dashboard/../admin",
            "https://app.axs-mx.com/admin", "https://app.axs-mx.com/dashboard#redirect"}) assertFalse(url,RoutePolicy.allowed(url));
    }
}
