import re

with open('bot.py', 'r') as f:
    content = f.read()

old_sync = """        if GUILD_ID:
            guild_object = discord.Object(id=GUILD_ID)
            bot.tree.copy_global_to(guild=guild_object)
            bot.tree.clear_commands(guild=None)
            await bot.tree.sync()
            synced = await bot.tree.sync(guild=guild_object)
            print(f"Synced {len(synced)} commands to guild {GUILD_ID} (instant)")
        else:
            synced = await bot.tree.sync()
            print(f"Synced {len(synced)} commands globally")
    except Exception as exc:
        print(f"Sync error: {exc}")"""

new_sync = """        if GUILD_ID:
            guild_object = discord.Object(id=GUILD_ID)
            bot.tree.copy_global_to(guild=guild_object)
            
            try:
                # Try to sync to the guild
                synced = await bot.tree.sync(guild=guild_object)
                # If successful, we can clear global to avoid duplicates
                bot.tree.clear_commands(guild=None)
                await bot.tree.sync()
                print(f"Synced {len(synced)} commands to guild {GUILD_ID} (instant)")
            except discord.Forbidden:
                print(f"\n[!] 403 FORBIDDEN: The bot lacks 'applications.commands' permission in guild {GUILD_ID}.")
                print("[!] Local fallback: Using global commands for this session so the bot doesn't break, but PLEASE RE-INVITE the bot with the correct scopes.\n")
                # Fallback: don't clear global commands locally so old cached global interactions still trigger our code
        else:
            synced = await bot.tree.sync()
            print(f"Synced {len(synced)} commands globally")
    except Exception as exc:
        print(f"Sync error: {exc}")"""

content = content.replace(old_sync, new_sync)

with open('bot.py', 'w') as f:
    f.write(content)

print("Updated bot.py sync logic")
