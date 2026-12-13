package com.synappssys.axs;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

public final class RoleChooserActivity extends Activity {
    private TextView status;
    @Override public void onCreate(Bundle savedState) {
        super.onCreate(savedState);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL); content.setGravity(Gravity.CENTER);
        content.setPadding(dp(28), dp(40), dp(28), dp(28));
        content.setFitsSystemWindows(true);
        ImageView logo = new ImageView(this); logo.setImageResource(R.mipmap.ic_launcher);
        logo.setContentDescription("AXS"); content.addView(logo, new LinearLayout.LayoutParams(dp(92),dp(92)));
        text(content,"AXS",32,Color.WHITE);
        text(content,"Residencial San Luis",18,Color.LTGRAY);
        text(content,"Selecciona cómo vas a usar AXS",16,Color.WHITE);
        action(content,"Entrar como residente","resident");
        action(content,"Entrar a caseta","guard");
        text(content,"Tu cuenta determina los permisos disponibles.",14,Color.LTGRAY);
        status=text(content,"",14,Color.rgb(229,255,0)); status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        ScrollView scroll = new ScrollView(this); scroll.setFillViewport(true); scroll.addView(content);
        setContentView(scroll);
        String previous = getSharedPreferences("axs_device",MODE_PRIVATE).getString("mode",null);
        if (savedState == null && previous != null) open(previous);
    }
    private void action(LinearLayout parent,String label,String mode) {
        Button button = new Button(this); button.setText(label); button.setAllCaps(false); button.setTextSize(17);
        button.setTextColor(Color.rgb(8,11,20)); button.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(229,255,0)));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1,dp(62)); params.topMargin=dp(18);
        parent.addView(button,params); button.setOnClickListener(v->open(mode));
    }
    private TextView text(LinearLayout parent,String value,int size,int color) {
        TextView view = new TextView(this); view.setText(value); view.setTextSize(size); view.setTextColor(color);
        view.setGravity(Gravity.CENTER); view.setPadding(0,dp(12),0,dp(4));parent.addView(view);return view;
    }
    private void open(String mode) {
        ConnectivityManager connectivity = (ConnectivityManager)getSystemService(CONNECTIVITY_SERVICE);
        NetworkCapabilities network = connectivity == null ? null : connectivity.getNetworkCapabilities(connectivity.getActiveNetwork());
        if (network == null || !network.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
            status.setText("Conéctate a Internet para consultar y registrar movimientos. Después vuelve a tocar tu acceso."); return;
        }
        getSharedPreferences("axs_device",MODE_PRIVATE).edit().putString("mode",mode).apply();
        try { startActivity(new Intent(this,AxsTrustedActivity.class)); }
        catch (RuntimeException unavailable) { status.setText("No pudimos abrir AXS. Comprueba que tengas un navegador compatible actualizado e intenta de nuevo."); }
    }
    private int dp(int value) { return Math.round(value*getResources().getDisplayMetrics().density); }
}
