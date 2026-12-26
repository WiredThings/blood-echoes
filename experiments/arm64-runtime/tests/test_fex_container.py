"""Storage transaction controls; authored bytes are not FEX execution evidence."""
import hashlib,json,os,shutil,struct,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_container as c

class Container(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='fex-container-',dir='/private/tmp')
        self.root=Path(self.temp.name);self.key='12'*32;self.sources={}
    def tearDown(self):self.temp.cleanup()
    def source(self,n,catalog=True,paged=False):
        native=bytes([n])*8192;seeds=hashlib.sha256(('seed'+str(n)).encode()).digest()
        a=c.Source('shard-'+seeds.hex()+'.becc',c.sha(native),len(native));(self.root/a.name).write_bytes(native)
        b=None
        if catalog:
            raw=b'catalog-'+bytes([n])*192;root_bytes=0
            if paged:
                unit=raw;root_bytes=236;total=root_bytes+len(unit)
                raw=struct.pack('<8s32s32s20sQQQQQQQ',b'BFXPAGE1',bytes.fromhex(self.key),a.digest,bytes(20),16384,a.size,4096,4096,1,1,total)
                raw+=struct.pack('<QQ',0,0)+struct.pack('<QQQQQ32s',0,4096,128,root_bytes,len(unit),c.sha(unit));raw+=unit
            digest=c.sha(raw[:root_bytes]if root_bytes else raw)
            b=c.Source('units-shard-'+digest.hex()+'.becc.bin',digest,len(raw),root_bytes);(self.root/b.name).write_bytes(raw)
        self.sources[n]=(a,b,seeds)
        return n
    def directory(self,ids,version=3):
        raw=bytearray(struct.pack('<8sQ32sQQQ',('BFXDIR0'+str(version)).encode(),16384,bytes.fromhex(self.key),len(ids),0,0))
        for n in ids:
            a,b,seeds=self.sources[n];raw.extend(struct.pack('<QQ32s32s',a.size,4096,a.digest,seeds))
            if version>=2:raw.extend(struct.pack('<Q32s',b.size if b else 0,b.digest if b else bytes(32)))
            if version==3:raw.extend(struct.pack('<Q',b.root_bytes if b else 0))
        raw.extend(c.sha(raw));(self.root/'directory.bin').write_bytes(raw)
        return dict(state=c.stamp(self.root/'directory.bin'),sha256=c.sha(raw).hex())
    def prepare(self,receipt=None,**kw):return c.prepare(self.root,key=self.key,directory_receipt=receipt,**kw)
    def selected(self):
        directory=c.read_directory(self.root/'directory.bin',self.key)
        index=c.decode_index((self.root/c.INDEX_NAME).read_bytes(),directory.key,directory.digest,directory.rows)
        for row,pair in zip(directory.rows,index.routes):
            for source,route in zip(row,pair):
                if source is None:self.assertEqual(route,0);continue
                digest,size=index.packs[route>>56];path=self.root/c.pack_name(digest)
                self.assertEqual(path.stat().st_size,size)
                with path.open('rb')as f:
                    self.assertEqual(f.read(c.PACK_HEADER.size),c.PACK_HEADER.pack(b'BFXBLOB1',directory.key))
                    f.seek(route&c.OFFSET_MASK);actual=f.read(source.size)
                self.assertEqual(c.sha(actual[:source.root_bytes]if source.root_bytes else actual),source.digest)
                self.assertEqual(actual,(self.root/source.name).read_bytes())
        return index
    def files(self):return {p.name:p.read_bytes()for p in self.root.glob('container-*.bin')if c.HEX.fullmatch(p.stem.removeprefix('container-'))}
    def test_cold_then_warm_reads_no_sources_or_directory(self):
        receipt=self.directory([self.source(1),self.source(2)]);first=self.prepare(receipt)
        self.assertEqual(first['source_reads'],4);self.selected();before=self.files()
        original=c.opened
        def only_memo(path):
            self.assertEqual(Path(path).name,c.MEMO);return original(path)
        with patch.object(c,'opened',side_effect=only_memo),patch.object(c,'read_directory',side_effect=AssertionError('warm directory read')):
            with patch.object(c,'opened_source',side_effect=AssertionError('warm source open')):repeat=self.prepare(receipt)
        self.assertEqual(repeat['status'],'reused');self.assertEqual(repeat['source_reads'],0);self.assertFalse(repeat['index_rewritten']);self.assertEqual(before,self.files())
    def test_increment_appends_only_new_bytes_and_reorders_without_copy(self):
        self.prepare(self.directory([self.source(1)]));old=self.selected();before=self.files()
        report=self.prepare(self.directory([self.source(2),1]));self.assertEqual(report['source_reads'],2);self.assertFalse(report['compacted'])
        index=self.selected();self.assertEqual(index.packs[0],old.packs[0]);self.assertEqual(before,{k:v for k,v in self.files().items()if k in before})
        report=self.prepare(self.directory([1,2]));self.assertEqual(report['source_reads'],0);self.assertEqual(report['copied_bytes'],0);self.selected()
    def test_unchanged_payloads_deduplicate_across_shard_rows(self):
        self.source(1);self.sources[2]=self.sources[1];report=self.prepare(self.directory([1,2]));self.assertEqual(report['source_reads'],2)
        index=self.selected();self.assertEqual(index.routes[0],index.routes[1])
    def test_old_directory_formats_and_no_catalog(self):
        self.source(1,catalog=False)
        for version in (1,2,3):
            report=self.prepare(self.directory([1],version));self.selected()
            self.assertEqual(report['source_reads'],1 if version==1 else 0)
    def test_same_bytes_new_directory_inode_reuses_payloads(self):
        self.prepare(self.directory([self.source(1)]));path=self.root/'directory.bin';other=self.root/'replacement';other.write_bytes(path.read_bytes());os.replace(other,path)
        report=self.prepare(dict(state=c.stamp(path),sha256=c.sha(path.read_bytes()).hex()))
        self.assertEqual(report['source_reads'],0);self.selected()
    def test_damaged_one_of_two_packs_repairs_only_affected_sources(self):
        self.prepare(self.directory([self.source(1)]));self.prepare(self.directory([1,self.source(2)]));index=self.selected()
        broken=self.root/c.pack_name(index.packs[1][0]);old=broken.read_bytes();broken.write_bytes(old[:-1]+bytes([old[-1]^1]))
        report=self.prepare();self.assertEqual(report['source_reads'],2);self.assertEqual(report['copied_bytes'],sum(s.size for s in self.sources[2][:2]if s))
        self.assertTrue(list(self.root.glob(broken.name+'.previous-*')));self.selected()
    def test_same_byte_pack_replacement_refreshes_only_changed_pin_without_route_rebuild(self):
        self.prepare(self.directory([self.source(1)]));receipt=self.directory([1,self.source(2)]);self.prepare(receipt)
        index=self.selected();path=self.root/c.pack_name(index.packs[1][0]);before=c.stamp(self.root/c.INDEX_NAME)
        replacement=self.root/'replacement-pack';replacement.write_bytes(path.read_bytes());os.replace(replacement,path)
        original=c.digest_file;reads=[]
        def digest(path,*args):
            reads.append(Path(path).name);return original(path,*args)
        with(patch.object(c,'read_directory',side_effect=AssertionError('unchanged routes decoded')),
             patch.object(c,'opened_source',side_effect=AssertionError('unchanged sources copied')),
             patch.object(c,'digest_file',side_effect=digest)):
            report=self.prepare(receipt)
        self.assertEqual(report['status'],'reused');self.assertEqual(report['refreshed_packs'],1)
        self.assertEqual(reads,[path.name]);self.assertEqual(report['verified_pack_bytes'],path.stat().st_size)
        self.assertFalse(report['index_rewritten']);self.assertEqual(c.stamp(self.root/c.INDEX_NAME),before)
        with patch.object(c,'digest_file',side_effect=AssertionError('same bytes hashed again')):
            self.assertEqual(self.prepare(receipt)['status'],'reused')
        self.selected()
    def test_changed_pack_corruption_is_hashed_once_then_only_affected_sources_repair(self):
        self.prepare(self.directory([self.source(1)]));receipt=self.directory([1,self.source(2)]);self.prepare(receipt)
        index=self.selected();path=self.root/c.pack_name(index.packs[1][0]);raw=path.read_bytes();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        original=c.digest_file;reads=[]
        def digest(path,*args):
            reads.append(Path(path).name);return original(path,*args)
        with patch.object(c,'digest_file',side_effect=digest):report=self.prepare(receipt)
        self.assertEqual(report['status'],'packed');self.assertEqual(report['source_reads'],2)
        # The verified bad-file pin is shared by routing and publication under
        # the same writer, avoiding repeated reads of that damaged container.
        self.assertEqual(reads.count(path.name),1)
        self.assertEqual(report['copied_bytes'],sum(s.size for s in self.sources[2][:2]if s));self.selected()
    def test_pack_mutation_after_refresh_read_never_commits_stale_pin(self):
        receipt=self.directory([self.source(1)]);self.prepare(receipt);index=self.selected();path=self.root/c.pack_name(index.packs[0][0])
        path.write_bytes(path.read_bytes());original=c.digest_file;read=False;mutated=False
        def digest(path,*args):
            nonlocal read
            value=original(path,*args);read=True;return value
        def race():
            nonlocal mutated
            if read and not mutated:mutated=True;path.write_bytes(b'corrupt after verified read')
        with patch.object(c,'digest_file',side_effect=digest):report=self.prepare(receipt,check=race)
        self.assertTrue(mutated);self.assertEqual(report['status'],'packed');self.assertEqual(report['source_reads'],2)
        self.selected()
    def test_pack_pin_refresh_interruption_preserves_index_and_original_memo(self):
        receipt=self.directory([self.source(1)]);self.prepare(receipt);index=self.selected();path=self.root/c.pack_name(index.packs[0][0])
        before=c.stamp(self.root/c.INDEX_NAME);old_memo=(self.root/c.MEMO).read_bytes();path.write_bytes(path.read_bytes())
        publish=c._publish_bytes
        def fail(root,path,raw,check):
            if path.name==c.MEMO:raise InterruptedError('authored pack pin checkpoint interruption')
            return publish(root,path,raw,check)
        with patch.object(c,'_publish_bytes',side_effect=fail),self.assertRaisesRegex(InterruptedError,'checkpoint interruption'):
            self.prepare(receipt)
        self.assertEqual(c.stamp(self.root/c.INDEX_NAME),before);self.assertEqual((self.root/c.MEMO).read_bytes(),old_memo)
        with patch.object(c,'read_directory',side_effect=AssertionError('unchanged routes decoded on resume')):
            report=self.prepare(receipt)
        self.assertEqual(report['refreshed_packs'],1);self.assertFalse(report['index_rewritten']);self.selected()
    def test_index_memo_interruption_does_not_reinterpret_old_ledger(self):
        self.prepare(self.directory([self.source(1)]));old_memo=(self.root/c.MEMO).read_bytes()
        self.directory([self.source(2)]);publish=c._publish_bytes
        def fail_memo(root,path,raw,check):
            if path.name==c.MEMO:raise InterruptedError('after index before receipt')
            return publish(root,path,raw,check)
        with patch.object(c,'_publish_bytes',side_effect=fail_memo):
            with self.assertRaises(InterruptedError):self.prepare()
        self.assertEqual((self.root/c.MEMO).read_bytes(),old_memo)
        self.directory([self.source(3),2]);report=self.prepare();self.assertEqual(report['source_reads'],4);self.selected()
    def test_index_memo_interruption_same_directory_recovers_without_payload_copy(self):
        self.prepare(self.directory([self.source(1)]));self.directory([self.source(2)]);publish=c._publish_bytes
        def fail_memo(root,path,raw,check):
            if path.name==c.MEMO:raise InterruptedError('after index before receipt')
            return publish(root,path,raw,check)
        with patch.object(c,'_publish_bytes',side_effect=fail_memo):
            with self.assertRaises(InterruptedError):self.prepare()
        with patch.object(c,'opened_source',side_effect=AssertionError('published payload recopied')):report=self.prepare()
        self.assertTrue(report['recovered_routes']);self.assertEqual(report['source_reads'],0);self.assertEqual(report['copied_bytes'],0);self.selected()
    def test_missing_memo_or_ledger_same_directory_recovers_from_original_binding(self):
        self.prepare(self.directory([self.source(1,paged=True)]));memo=json.loads((self.root/c.MEMO).read_text());Path(memo['ledger']['state'][0]).unlink();(self.root/c.MEMO).unlink()
        with patch.object(c,'opened_source',side_effect=AssertionError('valid indexed payload recopied')):report=self.prepare()
        self.assertTrue(report['recovered_routes']);self.assertEqual(report['source_reads'],0);self.selected()
    def test_interruption_before_index_keeps_previous_snapshot_readable(self):
        self.prepare(self.directory([self.source(1)]));index_before=(self.root/c.INDEX_NAME).read_bytes();old_packs=self.files();self.directory([1,self.source(2)])
        publish=c._publish_bytes
        def fail_index(root,path,raw,check):
            if path.name==c.INDEX_NAME:raise InterruptedError('before index')
            return publish(root,path,raw,check)
        with patch.object(c,'_publish_bytes',side_effect=fail_index):
            with self.assertRaises(InterruptedError):self.prepare()
        self.assertEqual(index_before,(self.root/c.INDEX_NAME).read_bytes());self.assertEqual(old_packs,{k:v for k,v in self.files().items()if k in old_packs})
        self.prepare();self.selected();self.assertFalse(list((self.root/'.fex-container-work').glob('*.part')))
    def test_source_corruption_and_race_do_not_commit(self):
        self.prepare(self.directory([self.source(1)]));before=(self.root/c.INDEX_NAME).read_bytes();self.directory([1,self.source(2)])
        path=self.root/self.sources[2][0].name;raw=path.read_bytes();path.write_bytes(b'x'+raw[1:])
        with self.assertRaisesRegex(ValueError,'checksum'):self.prepare()
        self.assertEqual((self.root/c.INDEX_NAME).read_bytes(),before);path.write_bytes(raw)
        changed=False
        def race():
            nonlocal changed
            if not changed and list((self.root/'.fex-container-work').glob('payload-*')):
                changed=True;self.directory([1])
        with self.assertRaisesRegex(ValueError,'directory changed'):self.prepare(check=race)
        self.assertEqual((self.root/c.INDEX_NAME).read_bytes(),before)
    def test_symlink_outputs_are_preserved_and_not_followed(self):
        self.directory([self.source(1)]);outside=self.root/'keep';outside.write_bytes(b'preserve');(self.root/c.INDEX_NAME).symlink_to(outside)
        with self.assertRaises(ValueError):self.prepare()
        self.assertEqual(outside.read_bytes(),b'preserve');self.assertTrue((self.root/c.INDEX_NAME).is_symlink())
    def test_malformed_memo_rebuilds_without_reading_external_receipt(self):
        receipt=self.directory([self.source(1)]);self.prepare(receipt);memo=json.loads((self.root/c.MEMO).read_text());memo['index']['state'][0]='/unrelated/container-index.bin';(self.root/c.MEMO).write_text(json.dumps(memo))
        report=self.prepare(receipt);self.assertEqual(report['status'],'packed');self.selected()
        (self.root/c.MEMO).write_text('[]');self.prepare(receipt);self.selected()
    def test_writer_contention_preserves_published_index(self):
        self.prepare(self.directory([self.source(1)]));before=(self.root/c.INDEX_NAME).read_bytes()
        with c.writer(self.root):
            with self.assertRaises(BlockingIOError):self.prepare()
        self.assertEqual(before,(self.root/c.INDEX_NAME).read_bytes())
    def test_work_cleanup_removes_only_owned_known_pending_files(self):
        self.directory([self.source(1)]);work=self.root/'.fex-container-work';work.mkdir(mode=0o700)
        (work/'payload-abcdefgh.part').write_bytes(b'crash');(work/'publish-abcdefgh.part').write_bytes(b'crash');(work/'unknown.part').write_bytes(b'keep');(work/'payload-12345678.part').symlink_to(work/'unknown.part')
        report=self.prepare();self.assertEqual(report['cleaned_pending'],2);self.assertEqual((work/'unknown.part').read_bytes(),b'keep');self.assertTrue((work/'payload-12345678.part').is_symlink())
    def test_empty_directory_does_not_publish_empty_index(self):
        report=self.prepare(self.directory([]));self.assertEqual(report['status'],'empty');self.assertFalse((self.root/c.INDEX_NAME).exists())
    def test_wrong_key_checksum_and_route_shape_rejected(self):
        self.prepare(self.directory([self.source(1)]));raw=(self.root/c.INDEX_NAME).read_bytes()
        with self.assertRaises(ValueError):c.decode_index(raw,bytes(32))
        with self.assertRaises(ValueError):c.decode_index(raw[:-1]+bytes([raw[-1]^1]),bytes.fromhex(self.key))
        with self.assertRaisesRegex(ValueError,'shard count'):c.decode_index(raw,bytes.fromhex(self.key),rows=[])
        index=self.selected();index.routes=[(c.OFFSET_MASK,0)];bad=c.encode_index(index)
        with self.assertRaisesRegex(ValueError,'route bounds'):c.decode_index(bad,bytes.fromhex(self.key))
    def test_paged_catalog_uses_root_and_range_hashes_then_reuses(self):
        receipt=self.directory([self.source(1,paged=True)]);source=self.sources[1][1]
        self.assertNotEqual(c.sha((self.root/source.name).read_bytes()),source.digest)
        self.prepare(receipt);self.selected();self.assertEqual(self.prepare(receipt)['source_reads'],0)
        report=self.prepare(self.directory([1,self.source(2,paged=True)]));self.assertEqual(report['source_reads'],2);self.selected()
    def test_paged_catalog_damaged_root_or_unit_is_not_published(self):
        self.directory([self.source(1,paged=True)]);source=self.sources[1][1];path=self.root/source.name;original=path.read_bytes()
        for at in (0,source.root_bytes,len(original)-1):
            changed=bytearray(original);changed[at]^=1;path.write_bytes(changed)
            with self.assertRaisesRegex(ValueError,'checksum'):self.prepare()
            self.assertFalse((self.root/c.INDEX_NAME).exists())
        path.write_bytes(original);self.prepare();self.selected()
    def test_paged_catalog_authenticated_bad_extent_is_rejected(self):
        self.source(1,paged=True);a,b,seeds=self.sources[1];raw=bytearray((self.root/b.name).read_bytes());struct.pack_into('<Q',raw,148+16+24,b.root_bytes+1)
        digest=c.sha(raw[:b.root_bytes]);bad=c.Source('units-shard-'+digest.hex()+'.becc.bin',digest,len(raw),b.root_bytes);(self.root/bad.name).write_bytes(raw);self.sources[1]=(a,bad,seeds);self.directory([1])
        with self.assertRaisesRegex(ValueError,'extent'):self.prepare()
    def test_source_copy_uses_pinned_child_without_per_file_path_resolution(self):
        self.directory([self.source(1,paged=True)]);original=c.stamp
        names={s.name for s in self.sources[1][:2]}
        def no_source_path(path):
            self.assertNotIn(Path(path).name,names,'source path walked instead of openat')
            return original(path)
        with patch.object(c,'stamp',side_effect=no_source_path):self.prepare()
        self.selected()
    def test_source_descriptor_still_rejects_links_modes_and_special_files(self):
        self.directory([self.source(1)]);path=self.root/self.sources[1][0].name;raw=path.read_bytes();saved=self.root/'source-preserved';path.rename(saved)
        for kind in ('symlink','hardlink','writable','fifo'):
            with self.subTest(kind=kind):
                if kind=='symlink':path.symlink_to(saved)
                elif kind=='hardlink':os.link(saved,path)
                elif kind=='writable':path.write_bytes(raw);path.chmod(0o666)
                else:os.mkfifo(path)
                with self.assertRaises((OSError,ValueError)):self.prepare()
                path.unlink();self.assertFalse((self.root/c.INDEX_NAME).exists())
    def test_source_post_read_stamp_rejects_same_content_rewrite(self):
        self.directory([self.source(1)]);source=self.sources[1][0];path=self.root/source.name;changed=False
        def rewrite():
            nonlocal changed
            if not changed and list((self.root/'.fex-container-work').glob('payload-*')):
                changed=True;path.write_bytes(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'changed during copy'):self.prepare(check=rewrite)
        self.assertFalse((self.root/c.INDEX_NAME).exists())
    def test_same_session_missing_storage_defers_without_source_reads_or_writes(self):
        receipt=self.directory([self.source(1)])
        with patch.object(c,'writer',side_effect=AssertionError('F3 cannot enter writer')):
            report=self.prepare(receipt,allow_write=False)
        self.assertEqual(report['status'],'deferred');self.assertFalse((self.root/'.fex-container-work').exists())
        self.prepare(receipt)
        with patch.object(c,'writer',side_effect=AssertionError('warm F3 cannot enter writer')):
            self.assertEqual(self.prepare(receipt,allow_write=False)['status'],'reused')
    def test_moved_generation_rehashes_actual_packs_once_without_recopy_or_old_access(self):
        receipt=self.directory([self.source(1,paged=True)]);self.prepare(receipt);old=self.root;new=old.with_name(old.name+'-moved');old.rename(new);self.root=new;self.addCleanup(shutil.rmtree,new)
        receipt=dict(state=c.stamp(new/'directory.bin'),sha256=receipt['sha256']);original=c.opened;hashed=c.digest_file;pack_reads=[]
        def no_old(path):
            self.assertFalse(Path(path).is_relative_to(old),'old cache path reopened');return original(path)
        def observed(path,*args):pack_reads.append(Path(path).name);return hashed(path,*args)
        with patch.object(c,'opened',side_effect=no_old),patch.object(c,'opened_source',side_effect=AssertionError('unchanged payload copied')),patch.object(c,'digest_file',side_effect=observed):
            first=self.prepare(receipt);repeat=self.prepare(receipt)
        self.assertEqual(first['source_reads'],0);self.assertEqual(first['copied_bytes'],0);self.assertEqual(len(pack_reads),1);self.assertEqual(repeat['status'],'reused');self.selected()
    def test_replacing_all_inputs_at_table_limit_avoids_compaction(self):
        with patch.object(c,'MAX_PACKS',2):
            self.prepare(self.directory([self.source(1)]));self.prepare(self.directory([1,self.source(2)]))
            report=self.prepare(self.directory([2,self.source(3)]));self.assertFalse(report['compacted']);self.assertEqual(report['source_reads'],2);self.selected()
    def test_real_table_limit_compacts_and_preserves_old_files(self):
        with patch.object(c,'MAX_PACKS',2):
            self.prepare(self.directory([self.source(1)]));self.prepare(self.directory([1,self.source(2)]));old=self.files()
            report=self.prepare(self.directory([1,2,self.source(3)]));self.assertTrue(report['compacted']);self.assertEqual(report['source_reads'],6);self.selected()
            self.assertEqual(old,{k:v for k,v in self.files().items()if k in old})
    def test_cold_generation_exceeding_preferred_segments_fits_native_capacity(self):
        receipt=self.directory([self.source(1),self.source(2),self.source(3)])
        with patch.object(c,'MAX_PACKS',2),patch.object(c,'MAX_SEGMENT',22000):
            report=self.prepare(receipt,segment_bytes=10000);self.assertEqual(report['packs'],2)
            self.assertEqual(report['source_reads'],6);self.assertFalse(report['compacted'])
            self.assertEqual(report['segment_target_bytes'],20000);self.selected()
            with patch.object(c,'opened_source',side_effect=AssertionError('warm source read')):
                self.assertEqual(self.prepare(receipt,segment_bytes=10000)['status'],'reused')
    def test_larger_incremental_segment_keeps_existing_payloads_without_compaction(self):
        with patch.object(c,'MAX_PACKS',2),patch.object(c,'MAX_SEGMENT',22000):
            self.prepare(self.directory([self.source(1)]),segment_bytes=10000);old=self.files()
            report=self.prepare(self.directory([1,self.source(2),self.source(3)]),segment_bytes=10000)
            self.assertEqual(report['packs'],2);self.assertEqual(report['source_reads'],4)
            self.assertFalse(report['compacted']);self.selected()
            self.assertEqual(old,{k:v for k,v in self.files().items()if k in old})
    def test_over_native_byte_capacity_refuses_before_payload_publication(self):
        receipt=self.directory([self.source(1),self.source(2),self.source(3)])
        with patch.object(c,'MAX_PACKS',2),patch.object(c,'MAX_SEGMENT',10000):
            with self.assertRaisesRegex(ValueError,'table byte capacity'):self.prepare(receipt,segment_bytes=10000)
        self.assertEqual(self.files(),{});self.assertFalse((self.root/c.INDEX_NAME).exists())
        self.assertFalse(list((self.root/'.fex-container-work').glob('*.part')))

if __name__=='__main__':unittest.main()
