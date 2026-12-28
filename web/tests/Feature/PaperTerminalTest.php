<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\File;
use PDO;
use Tests\TestCase;

class PaperTerminalTest extends TestCase
{
    public function test_terminal_is_loopback_only_and_cannot_start_a_session(): void
    {
        $this->withServerVariables(['REMOTE_ADDR' => '192.0.2.22'])->getJson('/api/paper')->assertForbidden();
        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])->postJson('/research/paper/start')->assertNotFound();
    }

    public function test_terminal_reads_one_session_and_persists_stop_without_mutating_trades(): void
    {
        $root = sys_get_temp_dir().'/cf-test-'.bin2hex(random_bytes(8));
        config(['confluence.data_root' => $root]);
        $this->getJson('/api/paper')->assertOk()->assertJsonPath('account', null);
        File::makeDirectory($root.'/forward', 0700, true);
        try {
            $db = new PDO('sqlite:'.$root.'/forward/paper.sqlite');
            $db->exec('CREATE TABLE sessions(id TEXT,state TEXT);
                CREATE TABLE trades(session TEXT,trade INTEGER,body TEXT);
                CREATE TABLE events(session TEXT,revision INTEGER,equity REAL,dd REAL);
                CREATE TABLE stops(session TEXT PRIMARY KEY)');
            $id = str_repeat('a', 32);
            $db->prepare('INSERT INTO sessions VALUES (?,?)')->execute([$id, '{"balance":1000}']);
            $this->getJson('/api/paper')->assertOk()->assertJsonPath('account.balance', 1000);
            $this->getJson('/api/paper?id=missing')->assertNotFound();
            for ($i = 0; $i < 2; $i++) {
                $this->postJson('/research/paper/'.$id.'/stop')->assertOk();
            }
            $this->assertEquals(1, $db->query('SELECT COUNT(*) FROM stops')->fetchColumn());
            $this->assertEquals(0, $db->query('SELECT COUNT(*) FROM trades')->fetchColumn());
        } finally {
            unset($db);
            File::deleteDirectory($root);
        }
    }
}
