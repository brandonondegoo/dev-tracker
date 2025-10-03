from database import Database


class AdminDashboard:
    def __init__(self):
        self.db = Database()

    def show_all_users(self):
        """Display all users and their wallets"""
        wallets = self.db.export_all_wallets()

        if not wallets:
            print("\n📭 No users yet!")
            return

        print("\n" + "=" * 80)
        print("📊 ALL TRACKED WALLETS BY ALL USERS")
        print("=" * 80 + "\n")

        current_user = None
        for chat_id, username, first_name, wallet, nickname, added_at in wallets:
            if current_user != chat_id:
                current_user = chat_id
                user_display = username or first_name or f"User {chat_id}"
                print(f"\n👤 {user_display} (ID: {chat_id})")
                print("-" * 60)

            print(f"  🪙 {nickname}")
            print(f"     Address: {wallet}")
            print(f"     Added: {added_at}")

    def show_statistics(self):
        """Display bot statistics"""
        stats = self.db.get_statistics()

        print("\n" + "=" * 80)
        print("📈 BOT STATISTICS")
        print("=" * 80)
        print(f"\n👥 Total Users: {stats['total_users']}")
        print(f"🪙 Total Wallets Tracked: {stats['total_wallets']}")
        print(f"📨 Total Notifications Sent: {stats['total_notifications']}")

        if stats['popular_wallets']:
            print("\n🔥 Most Popular Wallets:")
            print("-" * 60)
            for wallet, nickname, count in stats['popular_wallets']:
                print(f"  {nickname}: tracked by {count} user(s)")
                print(f"  Address: {wallet[:8]}...{wallet[-8:]}")

    def export_to_csv(self, filename='tracked_wallets.csv'):
        """Export all data to CSV"""
        try:
            import pandas as pd
            wallets = self.db.export_all_wallets()

            if not wallets:
                print("📭 No data to export")
                return

            df = pd.DataFrame(wallets, columns=[
                'chat_id', 'username', 'first_name',
                'wallet_address', 'nickname', 'added_at'
            ])

            df.to_csv(filename, index=False)
            print(f"✅ Exported to {filename}")
        except ImportError:
            print("❌ pandas not installed. Run: pip install pandas")


if __name__ == '__main__':
    print("🎛️ ADMIN DASHBOARD")
    admin = AdminDashboard()
    admin.show_statistics()
    admin.show_all_users()

    # Uncomment to export CSV
    # admin.export_to_csv()