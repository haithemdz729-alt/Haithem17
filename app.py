# app.py — نقطة التشغيل
# هذا الملف يستدعي البوت من bot.py ويشغله.
# فائدته: بعض منصات الاستضافة (Railway / Render / Heroku) تبحث عن app.py تلقائياً.
#
# ⚠️ مهم: bot.py يجب أن لا يشغّل البوت بنفسه.
#    احذف بلوك if __name__ == "__main__": من bot.py،
#    أو اجعله فارغاً، حتى لا يشتغل البوت مرتين ويتعارض.

import os
import time
import sys

try:
    from bot import bot, setup_commands
except ImportError as e:
    print(f"[IMPORT ERROR] تعذّر استيراد bot.py: {e}")
    sys.exit(1)


if __name__ == "__main__":
    print("✅ app.py: بدء تشغيل البوت...")
    print(f"PID: {os.getpid()}")

    # تسجيل أوامر القائمة (يحدث مرة واحدة عند الإقلاع)
    try:
        setup_commands()
    except Exception as e:
        print(f"[SETUP COMMANDS ERROR] {e}")

    # حلقة التشغيل مع إعادة المحاولة عند الخطأ
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=25)
        except KeyboardInterrupt:
            print("[STOP] تم الإيقاف يدوياً.")
            break
        except Exception as e:
            print(f"[POLLING ERROR] {e}")
            time.sleep(5)
