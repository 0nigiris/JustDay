package ru.onigiri.remo32;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Экран входящего звонка поверх блокировки: как у обычного телефона, две кнопки и имя. */
public class IncomingActivity extends Activity {
    static final String ACTION_GONE = "ru.onigiri.remo32.RING_GONE";

    private final BroadcastReceiver gone = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            finish();
        }
    };

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        float dp = getResources().getDisplayMetrics().density;

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setBackgroundColor(Color.BLACK);
        root.setPadding(0, (int) (140 * dp), 0, (int) (90 * dp));

        TextView name = new TextView(this);
        name.setText("Джарвис");
        name.setTextColor(Color.WHITE);
        name.setTextSize(40);
        root.addView(name);
        TextView sub = new TextView(this);
        sub.setText("звонит через JustDay");
        sub.setTextColor(Color.parseColor("#A1A1A6"));
        sub.setTextSize(17);
        root.addView(sub);

        LinearLayout.LayoutParams fill = new LinearLayout.LayoutParams(0, 0, 1);
        root.addView(new android.view.View(this), fill);

        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER);
        row.addView(button("Сбросить", "#FF453A", RingService.ACTION_DECLINE, dp));
        android.view.View gap = new android.view.View(this);
        row.addView(gap, new LinearLayout.LayoutParams((int) (90 * dp), 1));
        row.addView(button("Ответить", "#30D158", RingService.ACTION_ANSWER, dp));
        root.addView(row);
        setContentView(root);

        IntentFilter filter = new IntentFilter(ACTION_GONE);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(gone, filter, RECEIVER_NOT_EXPORTED);
        else registerReceiver(gone, filter);
    }

    private Button button(String label, String color, String action, float dp) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextColor(Color.WHITE);
        b.setAllCaps(false);
        GradientDrawable bg = new GradientDrawable();
        bg.setShape(GradientDrawable.OVAL);
        bg.setColor(Color.parseColor(color));
        b.setBackground(bg);
        b.setLayoutParams(new LinearLayout.LayoutParams((int) (80 * dp), (int) (80 * dp)));
        b.setOnClickListener(v -> {
            startService(new Intent(this, RingService.class).setAction(action));
            finish();
        });
        return b;
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(gone);
        super.onDestroy();
    }
}
