import sqlite3
from datetime import datetime


class Database:
    def __init__(self, db_path='bot_data.db'):
        self.db_path = db_path
        self.init_database()

    def init_database(self):
        """Create tables if they don't exist"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Users table
        cursor.execute('''
                       CREATE TABLE IF NOT EXISTS users
                       (
                           chat_id
                           INTEGER
                           PRIMARY
                           KEY,
                           username
                           TEXT,
                           first_name
                           TEXT,
                           joined_at
                           TIMESTAMP
                           DEFAULT
                           CURRENT_TIMESTAMP,
                           notifications_enabled
                           INTEGER
                           DEFAULT
                           1
                       )
                       ''')

        # Tracked wallets table
        cursor.execute('''
                       CREATE TABLE IF NOT EXISTS tracked_wallets
                       (
                           id
                           INTEGER
                           PRIMARY
                           KEY
                           AUTOINCREMENT,
                           chat_id
                           INTEGER,
                           wallet_address
                           TEXT
                           NOT
                           NULL,
                           nickname
                           TEXT
                           NOT
                           NULL,
                           added_at
                           TIMESTAMP
                           DEFAULT
                           CURRENT_TIMESTAMP,
                           last_signature
                           TEXT,
                           is_active
                           INTEGER
                           DEFAULT
                           1,
                           FOREIGN
                           KEY
                       (
                           chat_id
                       ) REFERENCES users
                       (
                           chat_id
                       ),
                           UNIQUE
                       (
                           chat_id,
                           wallet_address
                       )
                           )
                       ''')

        # Notifications log
        cursor.execute('''
                       CREATE TABLE IF NOT EXISTS notifications
                       (
                           id
                           INTEGER
                           PRIMARY
                           KEY
                           AUTOINCREMENT,
                           chat_id
                           INTEGER,
                           wallet_address
                           TEXT,
                           token_mint
                           TEXT,
                           notification_type
                           TEXT,
                           sent_at
                           TIMESTAMP
                           DEFAULT
                           CURRENT_TIMESTAMP,
                           FOREIGN
                           KEY
                       (
                           chat_id
                       ) REFERENCES users
                       (
                           chat_id
                       )
                           )
                       ''')

        conn.commit()
        conn.close()

    def add_user(self, chat_id, username=None, first_name=None):
        """Add or update user"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            INSERT OR REPLACE INTO users (chat_id, username, first_name)
            VALUES (?, ?, ?)
        ''', (chat_id, username, first_name))

        conn.commit()
        conn.close()

    def add_wallet(self, chat_id, wallet_address, nickname):
        """Add wallet to tracking"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        try:
            cursor.execute('''
                           INSERT INTO tracked_wallets (chat_id, wallet_address, nickname)
                           VALUES (?, ?, ?)
                           ''', (chat_id, wallet_address, nickname))
            conn.commit()
            conn.close()
            return True
        except sqlite3.IntegrityError:
            conn.close()
            return False

    def get_user_wallets(self, chat_id):
        """Get all wallets for a user"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       SELECT wallet_address, nickname, added_at, last_signature
                       FROM tracked_wallets
                       WHERE chat_id = ?
                         AND is_active = 1
                       ''', (chat_id,))

        wallets = cursor.fetchall()
        conn.close()

        result = {}
        for w in wallets:
            result[w[0]] = {
                'nickname': w[1],
                'added_at': w[2],
                'last_signature': w[3]
            }

        return result

    def get_all_tracked_wallets(self):
        """Get ALL wallets from ALL users (for monitoring)"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       SELECT chat_id, wallet_address, nickname, last_signature
                       FROM tracked_wallets
                       WHERE is_active = 1
                       ''')

        wallets = cursor.fetchall()
        conn.close()

        # Return as dict: {chat_id: {wallet_address: {data}}}
        result = {}
        for chat_id, address, nickname, last_sig in wallets:
            if chat_id not in result:
                result[chat_id] = {}
            result[chat_id][address] = {
                'nickname': nickname,
                'last_signature': last_sig,
                'added_at': datetime.now().isoformat()
            }

        return result

    def update_last_signature(self, chat_id, wallet_address, signature):
        """Update the last processed transaction"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       UPDATE tracked_wallets
                       SET last_signature = ?
                       WHERE chat_id = ?
                         AND wallet_address = ?
                       ''', (signature, chat_id, wallet_address))

        conn.commit()
        conn.close()

    def remove_wallet(self, chat_id, wallet_address):
        """Soft delete wallet"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       UPDATE tracked_wallets
                       SET is_active = 0
                       WHERE chat_id = ?
                         AND wallet_address = ?
                       ''', (chat_id, wallet_address))

        conn.commit()
        conn.close()

    def log_notification(self, chat_id, wallet_address, token_mint, notif_type):
        """Log sent notifications"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       INSERT INTO notifications (chat_id, wallet_address, token_mint, notification_type)
                       VALUES (?, ?, ?, ?)
                       ''', (chat_id, wallet_address, token_mint, notif_type))

        conn.commit()
        conn.close()

    def get_statistics(self):
        """Get bot statistics"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('SELECT COUNT(DISTINCT chat_id) FROM users')
        total_users = cursor.fetchone()[0]

        cursor.execute('SELECT COUNT(*) FROM tracked_wallets WHERE is_active = 1')
        total_wallets = cursor.fetchone()[0]

        cursor.execute('SELECT COUNT(*) FROM notifications')
        total_notifications = cursor.fetchone()[0]

        cursor.execute('''
                       SELECT wallet_address, nickname, COUNT(*) as track_count
                       FROM tracked_wallets
                       WHERE is_active = 1
                       GROUP BY wallet_address
                       ORDER BY track_count DESC LIMIT 10
                       ''')
        popular_wallets = cursor.fetchall()

        conn.close()

        return {
            'total_users': total_users,
            'total_wallets': total_wallets,
            'total_notifications': total_notifications,
            'popular_wallets': popular_wallets
        }

    def export_all_wallets(self):
        """Export all tracked wallets"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
                       SELECT u.chat_id,
                              u.username,
                              u.first_name,
                              w.wallet_address,
                              w.nickname,
                              w.added_at
                       FROM tracked_wallets w
                                JOIN users u ON w.chat_id = u.chat_id
                       WHERE w.is_active = 1
                       ORDER BY w.added_at DESC
                       ''')

        wallets = cursor.fetchall()
        conn.close()

        return wallets